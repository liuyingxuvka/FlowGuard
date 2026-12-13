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
    assert new.count('"test_fees.py"')==1
    py=base/'venv/bin/python'
    with tempfile.TemporaryDirectory(dir=base) as d:
        tmp=Path(d)
        script=tmp/'run_demo.py'
        script.write_text(new)
        env=dict(PATH=f'{py.parent}:'+os.defpath,LANG='C.UTF-8',HOME=d,XDG_CACHE_HOME=d,GIT_CONFIG_NOSYSTEM='1',TMPDIR=d,
                 GIT_CONFIG_GLOBAL='/dev/null',GIT_AUTHOR_DATE='2000-01-01T00:00:00+00:00',GIT_COMMITTER_DATE='2000-01-01T00:00:00+00:00')
        p=sp.run([str(py),str(script)],env=env,cwd=d,capture_output=True)
        (base/'demo-full.log').write_bytes(p.stdout)
        (base/'demo-full.err').write_bytes(p.stderr)
        frames=p.stdout.split(b'\n=== ')
        assert len(frames)==5, len(frames)
        levels=[]
        for f in frames[1:4]:
            lines=f.splitlines()
            headings=[s for s in lines if re.match(rb'^FlowGuard \d+\.\d+ \(',s)]
            levels.append(dict(exit=int(re.search(rb'exit (\d+)',lines[0])[1]), passed=bool(re.search(rb'\b2 passed\b',f)),warnings=sum(s.startswith(b'red:') for s in lines),scoped=any(b'partial run' in s for s in headings),title_bytes=[len(t) for t in headings]))
        out[x]=dict(base=(base/'source').read_text().strip(),before=hashlib.sha256(old.encode()).hexdigest(),after=hashlib.sha256(new.encode()).hexdigest(),exit=p.returncode,rows=levels)
        print(x,p.returncode,levels,flush=True)
(dir/'demo-scope.json').write_text(json.dumps(out,indent=2)+'\n')
