"""Use the actual project pytest adapter and public query; no generated route summaries."""
from pathlib import Path
import os,sys,subprocess,json
from tempfile import TemporaryDirectory
root=Path(__file__).resolve().parent
env=dict(os.environ,PYTHONPATH=str(Path(sys.argv[1]).resolve()),PYTHONDONTWRITEBYTECODE='1',NO_COLOR='1')
def go(q,*args):
    r=subprocess.run([sys.executable,'-B','-m',*args],cwd=q,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    return r.returncode,r.stdout
body="""class Session:
    def __init__(self): self.blocked=False

    # flowguard: event COLD()
    def start(self): pass

    # flowguard: event FAIL()
    def failed(self): self.blocked = True

    # flowguard: event DESK()
    def desk(self): pass

    # flowguard: event QUIT()
    def quit(self): pass

    # flowguard: event NEW()
    def create(self) -> bool: return not self.blocked
"""
policy="""from flowguard.intent import flow,Node
flow('ROUTE',source='doc POLICY.md "The project screen allows start or recovery before exit or creation."',
 nodes=[Node('start','COLD',start=True),Node('failed','FAIL',start=True),Node('desk','DESK'),Node('quit','QUIT',end=True),Node('create','NEW',end=True)],
 edges=[('start','desk'),('failed','desk'),('desk','quit'),('desk','create')])
"""
program="""from app import Session
def test_after_failure():
    p=Session()
    p.failed()
    p.desk()
    p.quit()
"""
extra="""def test_fresh():
    p=Session()
    p.start()
    p.desk()
    assert p.create()
"""
more="""def test_recovery():
    p=Session()
    p.failed()
    p.desk()
    assert p.create()
"""
for number,tests in enumerate([program,program+extra,program+extra+more,program+extra+more]):
    with TemporaryDirectory(dir=root) as td:
        q=Path(td)
        (q/'POLICY.md').write_text('The project screen allows start or recovery before exit or creation.\n')
        (q/'tests/intent').mkdir(parents=True)
        (q/'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\naddopts = "-p flowguard.intent.plugin"\n[tool.flowguard]\nauthority_docs=["POLICY.md"]\n')
        (q/'tests/intent/policy.py').write_text(policy)
        (q/'app.py').write_text(body if number<3 else body.replace('blocked = True','blocked = False'))
        (q/'tests/test_app.py').write_text(tests)
        (q/'tests/test_flowguard_intent.py').write_text('def test_flowguard_intent(request):\n from flowguard.intent.plugin import sentinel\n sentinel(request.config)\n')
        code,out=go(q,'pytest','-q','--tb=short')
        status,shown=go(q,'flowguard','show','ROUTE')
        _,last=go(q,'flowguard','show','--last','--full')
        for key,s in [('pytest',out),('routes',shown),('details',last)]:
            (root/f'cited{number}-{key}.log').write_text(s)
        print(number,code,status)
        for s in [out,shown,last]:
            print([r[:149] for r in s.splitlines() if (' -> ' in r and any(w in r for w in ['desk','ROUTE'])) or r.startswith('FAILED')][:6])

