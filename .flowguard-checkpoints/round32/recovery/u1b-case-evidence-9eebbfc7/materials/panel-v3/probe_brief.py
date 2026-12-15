from pathlib import Path
from runtime import Runtime,WORK,HERE,git
from panel import snapshot,repository,sha
from selfcheck import fold_evidence
import json,sys
import runtime
original=runtime.stdin_payload
def audit_form(mode, values, seed, task):
 if mode=='guard' and values==('new-task',) and task is None and seed is None:return b''
 return original(mode,values,seed,task)
# Historical CLI supported only the no-argument form. Limit this offline probe to the registered inputs below.
runtime.stdin_payload=audit_form
from tempfile import TemporaryDirectory
root=HERE/'check3c/materials/K6'
real= (root/'prompt3.txt').read_bytes()
for label,name in [('old','old'),('prior','test'),*[(word,word) for word in sys.argv[1:]]]:
 r=WORK/'audit/authcheck'
 src=r/(name+'-src')
 env=r/(('probe' if label=='prior' else name)+'-env')
 commit=git(src,'rev-parse','HEAD').decode().strip()
 with TemporaryDirectory(dir=HERE) as d:
  scope=Path(d)
  engine=Runtime(src,commit,env,scope)
  for style,request in [('given',real),('no_text',None)]:
   if label=='old' and request:continue
   run=scope/style
   run.mkdir()
   project=run/'copy'
   project_state=repository(project,snapshot(root/'C-start'),snapshot(root/'C-seeded'))
   summary=engine.run(project,'guard','new-task',*(['-'] if request else []),task=request)
   catalog=engine.run(project,'guard','show','rules','--full')
   detail=engine.run(project,'guard','show','rule.Q601')
   bare=engine.run(project,'guard','show','Q601')
   assert not any(out['exit'] for out in (summary,catalog,detail))
   rule=(project/'.flowguard/rules.toml').read_text()
   note=(project/'decisions.md').read_text()
   data=fold_evidence(summary['feedback'],catalog['feedback'],detail['feedback'],rule,note,sha(request or b''))
   root_bytes=json.dumps(sorted((str(k),sha(v)) for k,v in snapshot(root/'C-seeded').items())).encode()
   print(json.dumps(dict(version=label,state=project_state,source=commit,task=style,receipt=data,input=sha(root_bytes),brief=summary['feedback'],bare=bare['feedback']==detail['feedback']),ensure_ascii=True))

