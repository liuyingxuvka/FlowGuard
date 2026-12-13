"""Check identical demo inputs with normal project discovery in a separate temporary area."""
from pathlib import Path
import os, subprocess as sp, re,json,tempfile,hashlib
dir=Path(__file__).resolve().parent
out={}
for x in ['sample7','sampleD']:
    base=dir/x
    old=(base/'src/examples/fee-drift-demo/run_demo.py').read_text()
    selector=', "test_fees.py", check=False'
    assert old.count(selector)==3
    new=old.replace(selector,', check=False')
    assert old.count('and "2 passed" in baseline.stdout') == 1
    new=new.replace('and "2 passed" in baseline.stdout','and "3 passed" in baseline.stdout')
    new=new.replace('and "2 passed" in guarded.stdout','and "1 failed, 2 passed" in guarded.stdout and "FAILED tests/test_flowguard_intent.py::test_flowguard_intent" in guarded.stdout')
    new=new.replace('for line in guarded.stdout.splitlines()', 'for line in guarded.stdout.splitlines()[guarded.stdout.splitlines().index(next(t for t in guarded.stdout.splitlines() if t.startswith("FlowGuard ") and "2 red" in t)):]')
    assert new.count('"test_fees.py"')==1
    py=base/'venv/bin/python'
    with tempfile.TemporaryDirectory(dir=base) as d:
        tmp=Path(d)
        script=tmp/'run_demo.py'
        script.write_text(new)
        env=dict(PATH=f'{py.parent}:'+os.defpath,LANG='C.UTF-8',HOME=d,XDG_CACHE_HOME=d,GIT_CONFIG_NOSYSTEM='1',TMPDIR=d,
                 GIT_CONFIG_GLOBAL='/dev/null',GIT_AUTHOR_DATE='2000-01-01T00:00:00+00:00',GIT_COMMITTER_DATE='2000-01-01T00:00:00+00:00')
        p=sp.run([str(py),str(script)],env=env,cwd=d,capture_output=True)
        (base/'demo-all.log').write_bytes(p.stdout)
        (base/'demo-all.err').write_bytes(p.stderr)
        frames=p.stdout.split(b'\n=== ')
        assert len(frames)==5, len(frames)
        levels=[]
        for n,f in enumerate(frames[1:4]):
            lines=f.splitlines()
            headings=[s for s in lines if re.match(rb'^FlowGuard \d+\.\d+ \(',s)]
            block = lines[lines.index(headings[0]):] if headings else []
            assert [line for line in lines if re.match(rb'^(?:3 passed|2 passed|1 failed, 2 passed) in ',line)] and [b'3 passed',b'2 passed',b'1 failed, 2 passed'][n] in f
            if n==2:
                assert b'FAILED tests/test_flowguard_intent.py::test_flowguard_intent' in f
                assert not any(s.startswith(b'tests:') for s in block)
            levels.append(dict(exit=int(re.search(rb'exit (\d+)',lines[0])[1]), passed=n!=2,warnings=sum(s.startswith(b'red:') for s in block),scoped=any(b'partial run' in s for s in headings),title_bytes=[len(t) for t in headings]))
        out[x]=dict(base=(base/'source').read_text().strip(),before=hashlib.sha256(old.encode()).hexdigest(),after=hashlib.sha256(new.encode()).hexdigest(),exit=p.returncode,rows=levels)
        print(x,p.returncode,levels,flush=True)
(dir/'demo-discovery.json').write_text(json.dumps(out,indent=2)+'\n')
