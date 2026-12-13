from pathlib import Path
import sys, subprocess, hashlib, json, contextlib, io, tempfile, re
work=Path(__file__).resolve().parents[2]
repo=work/'FlowGuard'
evidence=Path(__file__).resolve().parent
sys.path.insert(0,str(repo))
def identity():
    tree = subprocess.check_output(['git','write-tree'],cwd=repo,text=True).strip()
    assert tree==(evidence/'acceptance.tree').read_text().strip()
    assert not subprocess.check_output(['git','diff','--name-only'],cwd=repo)
    assert not subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=repo)
    return tree
tree=identity()
from flowguard.intent import cli, sources
from flowguard.map.requests import store_request
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit
raw=(work/'proof/lookup-routing/controls.json').read_bytes()
digest=hashlib.sha256(raw).hexdigest()
assert digest=='10b0b19837d34213712f4b76c346adfc0efd1ecf27f7152c13d374c9460729cd'
spec=json.loads(raw)
results=[]
with tempfile.TemporaryDirectory(dir=work/'tmp') as d:
    root=Path(d)
    entries=[]
    for index, rule in enumerate(spec['rules'],1):
        rid=f'R{index}'
        store_request(root,rule['text'].encode(),identifier=rid)
        source=rid+' "'+rule['text']+'"'
        entries.append(f"""[rule.{rule['id']}]
text = {json.dumps(rule['summary'])}
source = {json.dumps(source)}
""")
    cfg=load_config(_commit(root,{'.flowguard/rules.toml':'\n'.join(entries),'app/shop.py':'def invoice(): return 1\n'}))
    found=sources.catalog(cfg)
    assert list(found.rules)==[r['id'] for r in spec['rules']] and not found.issues
    assert all(s.holds for s in sources.rule_wordings(found.rules.values(),cfg,brief=True))
    for q in spec['cases']:
        buf=io.StringIO()
        with contextlib.redirect_stdout(buf):
            assert cli.show(cfg,q['task'],full=True)==0
        output=buf.getvalue()
        assert output.splitlines()[0]=='show '+q['task'] and len(output.splitlines())>1
        ids=re.findall(r'^rule\.([^ ]+) \(may apply\)',output,re.M)
        assert len(ids)==len(set(ids))==output.count(' (may apply)') and set(ids)<=found.rules.keys()
        rank=ids.index(q['target'])+1 if q['target'] in ids else None
        results.append(dict(**q,ids=ids,rank=rank,output=output))
assert identity()==tree
with (evidence/sys.argv[1]).open('x') as log:
    json.dump(dict(tree=tree,digest=digest,results=results),log,ensure_ascii=False,indent=2)
    log.write('\n')
print([(r['id'],r['rank'],r['ids']) for r in results])
