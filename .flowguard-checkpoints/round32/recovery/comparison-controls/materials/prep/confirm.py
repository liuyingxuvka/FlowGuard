from pathlib import Path
import ast,hashlib,json
root=Path(__file__).resolve().parents[2]/'channel-a'
doc=json.loads((root/'private/closed.json').read_bytes())
assert doc['model_sessions']==1 and doc['matched_receipts'] and 0 < doc['counted']<=12
sha=lambda data:hashlib.sha256(data).hexdigest()
action=[]
for index in range(1,doc['counted']+1):
    name=f'{index:03}.json'
    req=json.loads((root/'channel/attempts'/name).read_bytes())
    res=json.loads((root/'private/receipts'/name).read_bytes())
    assert index==req['ordinal']==res['ordinal']
    assert sha(req['request'].encode())==req['request_sha256']
    response=json.dumps(res['response'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()+b'\n'
    assert sha(response)==res['response_sha256']
    assert req['input_bytes']<=8192 and res['response']['remaining']==12-index
    action.append(json.loads(req['request'])[0])
print('actions',action)
assert action.count('test')>=2 and 'replace' in action
checks=[json.loads((root/'private/receipts'/f'{i:03}.json').read_bytes())['response']['result']['exit'] for i,a in enumerate(action,1) if a=='test']
assert checks[0]==1 and checks[-1]==0
mod=ast.parse((root/'coordinator.py').read_text())
visible=next(ast.literal_eval(s.value) for s in mod.body if isinstance(s,ast.Assign) and isinstance(s.targets[0],ast.Name) and s.targets[0].id=='visible')
assert {k for k,text in visible.items() if sha(text.encode())!=doc['source'][k]}=={'card.py'}
src=(root/'visible/card.py').read_bytes()
assert sha(src)==doc['source']['card.py'] and src==b'def card(names):\n    return names[:2]\n'
code={}
exec(src,code)
for names,expected in [([],[]),([4],[4]),([3,2],[3,2]),([1,3,2],[1,3])]:
    assert code['card'](names)==expected
print('native tests',checks,'four independent cases passed')
