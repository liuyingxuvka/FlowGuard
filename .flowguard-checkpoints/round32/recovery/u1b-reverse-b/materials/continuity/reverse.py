import pathlib, os, sys, io, contextlib, collections, json, subprocess, re
from pathlib import Path
assert not set(os.environ)&{'DATABASE_URL','CENTRAL_DATABASE_URL','FLOWGUARD_PYTHON'}
w=Path(os.environ['WORK']);s=Path(os.environ['S'])
src=Path(sys.argv[1]).resolve()
os.chdir(os.environ['BR'])
sys.path.insert(0,str(src))
import flowguard
from flowguard.intent import anchors,cli
from flowguard.intent.config import load_config
from flowguard.structure import build
assert Path(flowguard.__file__).resolve().is_relative_to(src)
check=lambda: subprocess.check_output(['git','status','--porcelain'])
initial=check()
lock=json.loads((s/'boundary-lock').read_text())['B']
assert subprocess.check_output(['git','rev-parse','HEAD','HEAD^{tree}']).decode().splitlines()==lock['head']
cfg=load_config(Path.cwd())
d=json.loads((s/'B.selectors').read_bytes())
assert len(d)==13
expected=collections.defaultdict(set)
grouped=collections.defaultdict(set)
for path,qs in d.items():
 for q in qs:grouped[q].add(path)
with contextlib.closing(build(cfg.root,roots=cfg.roots)) as g:
 for a in anchors.collect(g).entries:
  if a.calibrated_by in grouped:
   expected[a.calibrated_by].add((a.name,a.file+':'+a.qual))
assert set(expected)==set(grouped)
c=collections.Counter(positions=len(d),requests=len(grouped))
for q,places in grouped.items():
 assert places<={p for _,p in expected[q]}
 with contextlib.redirect_stdout(io.StringIO()) as out:
  rc=cli.main(['show',q])
 text=out.getvalue()
 links=set(re.findall(r'^test link for (\S+) at (.+?) \(name only\)$',text,re.M))
 c['nonzero']+=bool(rc)
 c['missing_map']+='not on the map:' in text
 c['input_problems']+='input problem' in text
 c['links']+=len(places)
 c['return']+=len(places & {p for _,p in links})
 c['exact']+=links==expected[q]
 c['extra']+=len(links-expected[q])
assert initial==check()
print(json.dumps(c,sort_keys=True))
