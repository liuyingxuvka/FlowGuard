"""Public fictional lookup exercises only. No claim about the earlier private experiment."""
from pathlib import Path
import contextlib
import io
import json
import re
import sys
import tempfile

d=Path(__file__).resolve().parent
sys.path.insert(0,str(d/'source'))
from flowguard.intent import cli
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit
from hashlib import sha256
spec=(d/'synthetic-hardset.json').read_bytes()
assert sha256(spec).hexdigest()=='aaafc065044d27910a5a9541177c8c7f67b7afca629069e2e9b7963e971431f7'
cases=json.loads(spec)
out=[]
for case in cases['scenarios']:
    with tempfile.TemporaryDirectory(dir=d/'tmp') as directory:
        root=Path(directory)
        spec=[]; rules=[]
        for row in case['catalog']:
            text=json.dumps(row['text'])
            spec.append(row['text'])
            source=json.dumps('doc SPEC.txt '+text)
            rules.append(f'[rule.{row["id"]}]\ntext = {text}\nsource = {source}\n')
        _commit(root,{'pyproject.toml':'[tool.flowguard]\nauthority_docs = ["SPEC.txt"]\n',
                      '.flowguard/rules.toml':'\n'.join(rules), 'SPEC.txt':'\n'.join(spec)+'\n',
                      'cards.py':'def make_card(): return 1\n'})
        cfg=load_config(root)
        def lookup(query):
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                rc=cli.show(cfg,query,full=True)
            assert rc==0
            return buf.getvalue()
        assert f'rule.{case["target"]}:' in lookup('rule.'+case['target'])
        assert 'not on the map:' in lookup('unlistedpinwheel')
        assert 'cards.py:1' in lookup('make_card')
        assert 'module cards.py:' in lookup('cards.py')
        controls=[row for row in cases['controls'] if row['scenario']==case['name']]
        for group,rows in [('given_task',case['given_task']),('agent_rewrites',case['agent_rewrites']),('controls',controls)]:
            for i,row in enumerate(rows,1):
                text=lookup(row['text'])
                matches=[]
                for line in text.splitlines():
                    if 'may apply' in line:
                        matches.extend(re.findall(r'\brule\.([A-Za-z0-9_-]+)',line))
                target=case['target']
                rank=matches.index(target)+1 if target in matches else None
                result=dict(set=target,group=group,index=i,matches=matches,rank=rank,map_miss='not on the map:' in text)
                if group=='given_task':
                    expect=row['expected']
                    other=expect.get('before')
                    result['ok']=bool(rank and rank<=expect['max_rank'] and
                                      (other not in matches or rank < matches.index(other)+1))
                if group=='controls':
                    first=row['expected'].get('first')
                    result['ok']=matches[:1]==([first] if first else [])
                out.append(result)
assert len(out)==27
for kind in ('given_task','agent_rewrites','controls'):
    part=[row for row in out if row['group']==kind]
    print(kind,len(part),'target retrieved',sum(bool(row['rank']) for row in part),
          'map misses',sum(row['map_miss'] for row in part),'scored passes',sum(row.get('ok',0) for row in part))
with (d/sys.argv[1]).open('x') as f:
    json.dump(out,f,ensure_ascii=False,indent=2)
