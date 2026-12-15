"""Cross-check only aggregate navigation results on the two fixed exports."""
from pathlib import Path
from collections import defaultdict,Counter
import os,sys,hashlib,json,contextlib,subprocess,io
assert not set(os.environ)&{'DATABASE_URL','CENTRAL_DATABASE_URL','FLOWGUARD_PYTHON'}
s=Path(os.environ['S'])
src=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(src))
import flowguard
from flowguard.intent import cli, anchors
from flowguard.intent.config import load_config
from flowguard.structure import build
assert Path(flowguard.__file__).resolve().is_relative_to(src)
side=sys.argv[2]
assert side in ('A','B')
root=Path(os.environ['A' if side=='A' else 'BR'])
os.chdir(root)
git=lambda *args:subprocess.check_output(['git',*args])
status=git('status','--porcelain')
lock=json.loads((s/'boundary-lock').read_bytes())[side]
assert git('rev-parse','HEAD','HEAD^{tree}').decode().splitlines()==lock['head']
assert hashlib.sha256((s/(side+'.same')).read_bytes()).hexdigest()==lock['digest']
assert not git('diff','--name-only','HEAD')
cfg=load_config(root)
groups=defaultdict(set)
with contextlib.closing(build(root,roots=cfg.roots)) as graph:
    for a in anchors.collect(graph).entries:
        if a.kind!='sensor' or a.source_role!='production' or not a.qual:continue
        if (a.file.endswith('.py'))!=(side=='B'):continue
        groups[a.name].add((a.target,a.file,a.target_line or a.line))
m=Counter()
for name,pairs in sorted(groups.items()):
    wanted=len(pairs)>=2
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc=cli.main(['show', name])
    txt=out.getvalue()
    notices=txt.count('comparison does not vary string lengths or nested numbers')
    m['groups' if wanted else 'singles']+=1
    m['nonzero']+=bool(rc)
    m['named_locations']+=sum(f'anchor {name} -> {t} {f}:{ln}' in txt for t,f,ln in pairs)
    isrule='RULE '+name+':' in txt or 'FLOW '+name in txt
    m['also_rule']+=isrule
    m['also_rule_group']+=isrule and wanted
    m['header_mismatch']+=not isrule and 'show '+name not in txt
    m['locations']+=len(pairs)
    m['notices']+=notices
    m['missing']+=wanted and not notices
    m['extra']+=max(0,notices-int(wanted))

assert m['groups']==(22 if side=='A' else 1)
assert status==git('status','--porcelain')
print(json.dumps(m,sort_keys=True))

