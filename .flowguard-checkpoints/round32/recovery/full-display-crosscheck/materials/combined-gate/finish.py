"""Collect the two fresh invocations on the authorized exported snapshot and the five independent public cases."""
import hashlib,json,sys,subprocess,shutil
from pathlib import Path
from collections import Counter
def digest(data):
    return hashlib.sha256(data).hexdigest()
def read(path):
    return json.loads(path.read_bytes())
def data_file(key,data):
    p=out/key
    p.parent.mkdir(exist_ok=True,parents=True)
    with p.open('xb') as f:f.write(data)
    return {'path':key,'sha256':digest(data)}
def artifact(key,obj):
    return data_file(key,(json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
def git(src,*args):
    return subprocess.check_output(['git','-C',str(src),*args]).strip()
def identity_check(source,entry,rev):
    assert git(source,'rev-parse','HEAD').decode()==rev
    assert not git(source,'status','--porcelain')
    assert entry['source']==rev
def all_refs(obj):
    if isinstance(obj,dict):
        if set(('path','sha256'))<=obj.keys() and isinstance(obj['path'],str):yield obj
        for v in obj.values():yield from all_refs(v)
    elif isinstance(obj,list):
        for v in obj:yield from all_refs(v)
assert __debug__
root=Path.cwd().resolve()
out=Path(sys.argv[1]).absolute()
assert out.resolve()==out and out.parent==root/'private'/'fieldwalk'
a=root/'audit'
assert __debug__
d=read(out/'plan.json')
approved=sys.argv[2]
assert digest((out/'plan.json').read_bytes())==approved
for name,hash_ in d['methods'].items():assert digest((root/name).read_bytes())==hash_
for ref in [d['preconditions'],d['input_form_audit'],*d['public_receipts']]:
    assert digest((out/ref['path']).read_bytes())==ref['sha256']
e=read(out/'inventory.json')
pr=out.parent/('size-inputs-'+e['report_only']['purpose'])
assert digest((pr/'provisional.json').read_bytes())==d['raw_declaration']
for role,arm in e['arms'].items():
    source=a/('authcheck/old-src' if role=='reference' else 'discovery/pre-src')
    assert git(source,'rev-parse','HEAD').decode()==d[role] and not git(source,'status','--porcelain')
    r=pr/role
    for part in ['brief','clean']:
        name,=[name for name,run in d['runs'].items() if name.startswith(part+'_') and 'project_basis' in run]
        q=d['runs'][name]
        b=(r/(part+'.raw')).read_bytes()
        assert len(b.removesuffix(b'\n'))==read(r/'metrics.json')[part]['bytes']
        assert not (r/(part+'.err')).read_bytes()
        rec=dict(fixture=q['fixture'],argv=q['argv'],exit=int((r/(part+'.exit')).read_text()),raw_output=data_file(role+'/'+part+'.txt',b))
        if part=='brief':
            assert b' (code changed)' not in b and b'expired' not in b
            rec['allow_spans']={k:[] for k in d['brief_facts']}
        arm['runs'][name]=rec
for area in ('fresh','demo'):
    bundle=read(out/(area+'.json'))
    assert bundle['declaration_sha256']==approved
    assert set(bundle['arms'])==set(e['arms'])
    for role,arm in bundle['arms'].items():
        assert not set(e['arms'][role]['runs']) & set(arm['runs'])
        e['arms'][role]['runs'].update(arm['runs'])
        for link in all_refs(arm['runs']):
            f=(out/link['path']).resolve()
            assert f.is_relative_to(out) and f.is_file() and digest(f.read_bytes())==link['sha256']
for role,arm in e['arms'].items():
    assert set(arm['runs'])==set(d['runs'])
assert digest((out/'plan.json').read_bytes())==approved
e['declaration_sha256']=approved
print(artifact('evidence.json',e)['sha256'])
