"""Only synthetic cold projects. Never execute project tests during a source scan."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
if not __debug__:raise RuntimeError('Refusing unchecked smoke evidence')
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import WORK, ROOT, git,archive,environment,check_python,run,verified
D=verified(Path(os.environ['S'])/'equip')
with TemporaryDirectory(dir=D) as td:
    temp=Path(td)
    seed=temp/'seed'
    seed.mkdir()
    git(seed,'init','-q')
    (seed/'tests').mkdir()
    (seed/'backend').mkdir()
    (seed/'backend/package.json').write_text('{}')

    (seed/'pyproject.toml').write_text('[tool.flowguard]\n')
    (seed/'example.py').write_text('def sample(a): return a\n')
    forbid='from pathlib import Path\nPath("forbidden").touch()\nraise RuntimeError("Never execute project files")\n'
    (seed/'tests/test_contract.py').write_text(forbid)
    git(seed,'add','.')
    git(seed,'commit','-qm','Synthetic source only')
    tree=git(seed,'rev-parse','HEAD^{tree}').decode().strip()
    for side,venv,code in [('reference',D/'reference',WORK/'audit/authcheck/old-src'),
                            ('earlier',D/'earlier',WORK/'audit/discovery/pre-src')]:
        folder=temp/side
        folder.mkdir()
        root=folder/'project'
        archive(seed,root,tree)
        env=environment(folder,root,venv,code)
        env['PYTHONSAFEPATH']='1'
        check_python(folder,root,env,code)
        env['PYTHONPATH']=str(ROOT/'scan_only')
        for invalid in (['python','-B','-m','pytest'],['python','-B','-m','flowguard','check','--all']):
            try:run(folder,root,root,env,'wrong',invalid)
            except AssertionError:pass
            else:raise AssertionError("Disallowed project command reached the launcher")
        assert not (folder/'wrong.receipt').exists()
        def command(label,args,expected=0):
            audit=folder/(label+'.audit')
            guarded=dict(env,SCAN_RECEIPT=str(audit))
            rc=run(folder,root,root,guarded,label,['python','-B',*args])
            if rc!=expected:print(side,label,rc,(folder/(label+'.out')).read_text()[:330])
            assert rc==expected
            assert not os.path.lexists(root/'forbidden')
            assert not os.path.lexists(root/'.flowguard/cache/check-output.txt')
            assert (audit.read_text().splitlines() if audit.exists() else [])=={120:[],121:['active','blocked'],0:['active']}[expected]
        from verify_query import saved,verify
        for label,params in [('static',['check','--static']),('check',['check'])]:
            assert saved(root,label) is None
            for op,opts in ((label,params),(label+'-full',['show','--last','--full'])):
                command(op,['-m','flowguard',*opts])
                if op==label:before=saved(root,label)
            verify(folder,root,label,before)
        command('child',['-c','import subprocess;subprocess.run(["echo","bad"])'],121)
        command('exec',['-c','import runpy;runpy.run_path("tests/test_contract.py")'],121)
        command('socket',['-c','import socket;socket.socket().bind(("127.0.0.1",0))'],121)
        command('entry',['-c','import pytest;pytest.main([])'],121)
        # Negative control against site initialization on the generated test-only project.
        import subprocess
        assert (root/'backend/package.json').read_text()=='{}'
        probe=dict(env,SCAN_RECEIPT=str(folder/'optimize.audit'))
        assert subprocess.run(['python','-B','-O','-c','raise RuntimeError'],env=probe,cwd=root).returncode==120
        assert not (folder/'optimize.audit').exists()
        command('stale',['-c','pass'])
        rc=run(folder,root,root,dict(env,SCAN_RECEIPT=str(folder/'stale.audit')),'retry',['python','-B','-c','raise RuntimeError'])
        assert rc==120
        print(side,'four checks with active observer, eight negative controls confirmed')

