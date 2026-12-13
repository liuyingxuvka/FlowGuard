"""Capture the ordinary public input rows. No publish verdict is made from this file."""
from hashlib import sha256
from pathlib import Path
import json, os, re, runpy, subprocess as sp, sys
root = Path(__file__).resolve().parent
top = root.parents[1]
h = runpy.run_path(str(top / 'proof/first-use-reference/measure-first-use.py'))
b = root / sys.argv[1]
catalog = b / sys.argv[2]
catalog.mkdir()
source = b / 'src'
python = b / 'venv/bin/python'
def git(*args):
    return sp.check_output(['git', '-C', str(source), *args]).decode().strip()
def assert_source():
    assert git('rev-parse','HEAD') == (b / 'source').read_text().strip()
    assert git('status','--porcelain') == ''
def digest(data):
    return sha256(data).hexdigest()
def emit(rel, value):
    raw = value if isinstance(value, bytes) else json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2).encode() + b'\n'
    destination = catalog / rel
    with destination.open('xb') as f:
        f.write(raw)
    return dict(path=str(destination.relative_to(root)),sha256=digest(raw))
def act(name, cwd, env, argv):
    env = env.copy()
    env.pop('PYTHONPATH',None)
    env.pop('FG2_MAP_WORKERS',None)
    env['PATH']=str(python.parent)+os.pathsep+os.defpath
    env['VIRTUAL_ENV']=str(b/'venv')
    p=sp.run([str(python),*argv],env=env,cwd=cwd,capture_output=True)
    row=dict(exit=p.returncode,raw_output=emit(name+'.out',p.stdout),stderr=emit(name+'.err',p.stderr))
    if p.returncode:
        print(name, 'exited',p.returncode, file=sys.stderr)
    return row,p.stdout

assert_source()
who = json.loads(sp.check_output([str(python),'-B','-I','-c','''import flowguard,sys,importlib.metadata as md,platform,json
print(json.dumps([flowguard.__file__,flowguard.__version__,platform.python_implementation(),platform.python_version(),sys.platform,
 {p:md.version(p) for p in ('pytest','pytest-mock','iniconfig','packaging','pluggy','pygments')}]))''']))
assert Path(who[0]).resolve().is_relative_to(source)
arm = dict(committed_source=git('rev-parse','HEAD'), version=who[1], source_clean=True,
           interpreter=dict(implementation=who[2], version=who[3], platform=who[4],
           binary_sha256=digest(python.read_bytes()), ordinary_dependencies_sha256=emit('ordinary.json',who[5])['sha256']),runs={})
runs = arm['runs']
for name,args in [('init',['init']), ('brief_fresh',['new-task']), ('clean_fresh',['check','--static'])]:
    check,outside,env,commit = h['fixture'](catalog/name,source)
    snapshot=h['snapshot']
    def snap():
        return dict(checkout=snapshot(check,omit_git=True),git=snapshot(check/'.git'),outside=snapshot(outside))
    before=snap()
    fixture=dict(commit=commit,contents_sha256=emit(name+'.fixture.json',before['checkout'])['sha256'])
    if name=='init':
        preview,info=act('preview',check,env,['-m','flowguard','show','AGENTS.md'])
        assert preview['exit']==0 and before == snap()
        emit('preview.json',preview)
        emit('AGENTS.before', (check/'AGENTS.md').read_bytes())
    argv=['-m','flowguard',*args]
    row,raw=act(name,check,env,argv)
    after=snap()
    row.update(fixture=fixture,argv=['python',*argv])
    if name=='init':
        for path in after:
            row[path]=emit(path+'.json',dict(before=before[path],after=after[path]))
        generated=(check/'AGENTS.md').read_bytes()
        emit('AGENTS.after',generated)
        start,end=b'<!-- flowguard:start -->',b'<!-- flowguard:end -->\n'
        def block(value):
            assert value.count(start)==value.count(end)==1
            return value[value.index(start):value.index(end)+len(end)]
        assert block(generated)==block((source/'AGENTS.md').read_bytes())
        print(name,row['exit'], 'block',len(block(generated)), 'delta', len(generated)-before['checkout']['AGENTS.md']['bytes'])
    else:
        print(name,row['exit'],len(raw.splitlines()),'lines',len(raw),'bytes raw')
    runs[name]=row

demo = 'examples/fee-drift-demo/run_demo.py'
run=catalog/'demo'
outside,env=h['environment'](run,source)
payload=runpy.run_path(str(source/demo))
body={k:digest(payload[k].encode()) for k in ('CHECKOUT','BATCH_EXPORT','DRIFTED_EXPORT','TEST_FEES')}
dr,raw=act('demo',run,env,[str(source/demo)])
assert dr['exit']==0
fixture=dict(commit=git('rev-parse','v7.0.0^{commit}'),contents_sha256=emit('demo.fixture.json',body)['sha256'])
def section(label):
    matches=list(re.finditer(rb'^=== '+re.escape(label)+rb' \(exit (\d+)\) ===$',raw,re.M))
    assert len(matches)==1
    marker=matches[0]
    end = raw.find(b'\n=== ',marker.end())
    return int(marker[1]),marker.end(), len(raw) if end==-1 else end
native,start,stop=section(b'Native pytest after the edit')
assert b'2 passed' in raw[start:stop] and [x for x in raw[start:stop].splitlines() if x.startswith(b"FlowGuard ")] == [b"FlowGuard checks did not run: the pytest plugin was disabled."]
for key,label in [('clean_demo',b'Unchanged baseline with FlowGuard'),('dirty_demo',b'Same tests with FlowGuard after the edit')]:
    guard,start,stop=section(label)
    assert b'2 passed' in raw[start:stop]
    header=list(re.finditer(rb'^FlowGuard \d+\.\d+ \(',raw[start:stop],re.M))
    assert len(header)==1
    start += header[0].start()
    end=start
    for line in raw[start:stop].splitlines(keepends=True):
        if not line.strip() or re.match(rb'^=|^\d+ passed',line):
            break
        end+=len(line)
    block=raw[start:end].splitlines()
    print(key,'native',native,'guard',guard,len(block),'lines',sum(x.startswith(b'red:') for x in block),'visible reds')
    runs[key]=dict(dr,fixture=fixture,argv=['python',demo],native_exit=native,guard_exit=guard,span=[start,end])
    if key=='clean_demo':
        assert guard==0
assert_source()
emit('arm.json',arm)
