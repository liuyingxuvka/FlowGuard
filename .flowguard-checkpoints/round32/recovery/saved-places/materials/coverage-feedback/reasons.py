"""Replay the saved public report at the files that it actually named, in a disposable folder."""
import json,hashlib,io,sys,contextlib,subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import flowguard
from flowguard.intent import cache,cli,signals
from flowguard.intent.config import load_config
assert __debug__
here=Path(__file__).resolve().parent
assert Path(flowguard.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
raw=(here/'observed.txt').read_bytes()
assert hashlib.sha256(raw).hexdigest()=='3f8c72dc2305c0cb01ec051fa5c55011646b182fef038994126de7361e7c3cee'
payload=json.loads(raw)
gaps=[ln for ln in payload['lines'] if ln['kind']=='not compared' and ln['name'].startswith('not compared:')]
assert len(gaps)==18 and all(not ln['function'] for ln in gaps)
files=sorted({q.rpartition(':')[0] for ln in gaps for q in ln['places'] if ':' in q and q.startswith('flowguard/')})
assert len(files)==6 and all('..' not in q and q.endswith('.py') for q in files)
with TemporaryDirectory() as d:
    root=Path(d)
    for f in files:
        dest=root/f
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(subprocess.check_output(['git','-C',sys.argv[2],'show','eaf214d8:'+f]))
    cfg=load_config(root)
    cache.keep_last(cfg,payload)
    before=cache.read_runs(cfg)
    found=set()
    examined=set()
    for f in files:
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli.show(cfg,f,full=True)==0
        result=out.getvalue()
        hits=0
        for ln in gaps:
            locations=[p for p in ln['places'] if p.rpartition(':')[0]==f]
            if locations:
                examined.add(ln['name'])
                detail=signals.not_compared_details(ln['detail'])[2]
                if (ln['text'] in result and all('    '+reason in result for reason in detail)
                        and all('    at '+pl in result for pl in locations)):
                    found.add(ln['name'])
                    hits+=1
            else:
                assert ln['text'] not in result, (f,ln['name'])
        print(f,hits,flush=True)
    assert cache.read_runs(cfg)==before
    print(len(examined),'observed gaps;',len(found),'with location and reason;',len(before),'report unchanged')
    assert len(examined)==18 and len(found)==int(sys.argv[3])

