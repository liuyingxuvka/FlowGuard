"""Preserve raw bytes; compare the public scenario with identical fixtures and fixed Git metadata."""
import os,ast,re,sys,subprocess,json,hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
sha=lambda value:hashlib.sha256(value).hexdigest()
def code(root,cmd,env):
    return subprocess.run(cmd,cwd=root,env=env,capture_output=True,check=True).stdout
def fixture(contents):
    tree=ast.parse(contents)
    return {name.id:sha(ast.dump(node.value,include_attributes=False).encode()) for node in tree.body if isinstance(node,ast.Assign) for name in node.targets
        if isinstance(name,ast.Name) and name.id in {'CHECKOUT','BATCH_EXPORT','DRIFTED_EXPORT','TEST_FEES'}}
def sections(data,full):
    raw=data.splitlines(keepends=True)
    spans={}
    for label,key in [(b'Unchanged baseline with FlowGuard','clean_demo'),(b'Native pytest after the edit','native'),(b'Same tests with FlowGuard after the edit','dirty_demo')]:
        entries=[(i,m) for i,x in enumerate(raw) if (m:=re.fullmatch(rb'=== '+re.escape(label)+rb' \(exit (\d+)\) ===\n',x))]
        assert len(entries)==1, (key,len(entries))
        i,m=entries[0]
        end=next((j for j in range(i+1,len(raw)) if raw[j].startswith(b'=== ')),len(raw))
        current=raw[i+1:end]
        expect = b'3 passed' if full and key=='clean_demo' else b'2 passed'
        assert any(expect in x for x in current), key
        if full and key=='dirty_demo':
            assert any(b'1 failed, 2 passed' in x for x in current)
            assert any(b'FAILED tests/test_flowguard_intent.py::test_flowguard_intent' in x for x in current)
        assert int(m[1])==int(key=='dirty_demo')
        if key=='native':
            assert [x.strip() for x in current if x.startswith(b'FlowGuard ')] == [b'FlowGuard checks did not run: the pytest plugin was disabled.']
            continue
        heads=[k for k in range(i+1,end) if raw[k].startswith(b'FlowGuard ') and b'(since ' in raw[k]]
        assert len(heads)==1,key
        first=heads[0]
        stop=next((j for j in range(first+1,end) if not raw[j].strip() or re.match(rb'^=|^[0-9]+ passed',raw[j])),end)
        begin=sum(map(len,raw[:first]));limit=sum(map(len,raw[:stop]))
        text=data[begin:limit]
        assert text==b''.join(raw[first:stop])
        spans[key]=dict(exit=int(m[1]),span=[begin,limit],bytes=len(text.removesuffix(b'\n')),lines=stop-first,red_lines=sum(line.startswith(b'red: ') for line in raw[first:stop]),sha256=sha(text))
    return spans
def one(folder,source,commit,python,new):
    folder.mkdir(mode=0o700)
    stage=folder/'home'
    stage.mkdir(mode=0o700)
    env={'HOME':str(stage),'TMPDIR':str(stage),'XDG_CONFIG_HOME':str(stage),'XDG_CACHE_HOME':str(stage),
         'PATH':str(python.parent)+':/usr/bin:/bin','LC_ALL':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1',
         'GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1','PYTHONNOUSERSITE':'1',
         'GIT_AUTHOR_DATE':'2000-01-01T00:00:00Z','GIT_COMMITTER_DATE':'2000-01-01T00:00:00Z'}
    assert code(source,['git','rev-parse','HEAD'],env).decode().strip()==commit
    assert not code(source,['git','status','--porcelain'],env)
    assert Path(code(stage,[python,'-I','-B','-c','import flowguard;print(flowguard.__file__)'],env).decode().strip()).resolve().is_relative_to(source)
    script=source/'examples/fee-drift-demo/run_demo.py'
    contents=script.read_bytes()
    original=sha(contents)
    full=folder.name!='reference'
    if folder.name=='full_reference':
        assert contents.count(b', "test_fees.py", check=False')==3
        contents=contents.replace(b', "test_fees.py", check=False',b', check=False').replace(b'"2 passed" in baseline.stdout',b'"3 passed" in baseline.stdout')
    if folder.name=='candidate':
        contents=new.read_bytes()
    if full:
        script=stage/'run_demo.py'
        script.write_bytes(contents)
    proc=subprocess.run([python,'-I','-B',script],cwd=stage,env=env,capture_output=True)
    for stream in ('stdout','stderr'):
        (folder/stream).write_bytes(getattr(proc,stream))
    assert proc.returncode==0,proc.returncode
    assert not code(source,['git','status','--porcelain'],env)
    return dict(source=commit,script=sha(contents),fixture=fixture(contents),original=original,runs=sections(proc.stdout,full),exit=proc.returncode)
def main(args):
    root=Path(args[0]).resolve()
    pairs={}
    for i,name in enumerate(['reference','candidate','full_reference']):
        src,commit,py=args[1+3*(i%2):4+3*(i%2)]
        pairs[name]=one(root/name,Path(src),commit,Path(py),Path(args[7]))
        print(name,[(k,v['bytes'],v['lines'],v['red_lines']) for k,v in pairs[name]['runs'].items()],flush=True)
    assert pairs['reference']['fixture']==pairs['candidate']['fixture'] and len(pairs['reference']['fixture'])==4
    assert pairs['full_reference']['fixture']==pairs['reference']['fixture']
    assert len({p['runs']['clean_demo']['bytes'] for p in pairs.values()})==1
    assert all(p['runs']['clean_demo']['lines']==1 for p in pairs.values())
    assert pairs['candidate']['runs']['dirty_demo']['red_lines']==2
    (root/'facts.json').write_text(json.dumps(pairs,indent=2)+'\n')
if __name__=='__main__':main(sys.argv[1:])

