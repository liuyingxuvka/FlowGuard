from pathlib import Path
import json,sys,os,subprocess,runpy
root=Path(sys.argv[1])
cfg=runpy.run_path(os.environ['CTRL'])
commands=cfg['EXTRA_COMMANDS']|{'all-deep':('flowguard','check','--all','--deep')}
def git(p,*args):return subprocess.check_output(['git',*args],cwd=p)
data={}
for sample in ('deep','all'):
 for v in ('v7','next'):
    exe=Path(os.environ['OLDENV' if v=='v7' else 'NEWENV'])
    env=dict(os.environ,VIRTUAL_ENV=str(exe),PATH=str(exe/'bin')+os.pathsep+os.environ['PATH'])
    for key,args in commands.items():
        if sample=='deep' and key!='all-deep':continue
        label=f'overlay-{sample}-{key}-{v}'
        proj=root/label
        git(root,'clone','--no-local','-q',str(root/sample),str(proj))
        tree=git(proj,'rev-parse','HEAD^{tree}').decode().strip()
        assert tree==(root/(sample+'-'+v+'.tree')).read_text().strip()
        r=subprocess.run([exe/'bin/python','-m',*args],cwd=proj,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        (root/(label+'.log')).write_bytes(r.stdout)
        data[label]=dict(sample=sample,version=v,args=list(args),exit=r.returncode,tree=tree)
        print(label,r.returncode,flush=True)
with (root/'overlays.json').open('x') as file:json.dump(data,file,sort_keys=True)
