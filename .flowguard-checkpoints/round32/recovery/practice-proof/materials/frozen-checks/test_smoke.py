"""Private fixture smoke tests. Includes no real project and no formal observation."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import WORK, git,archive,environment,check_python,run,verified
from test_native import compare
D=verified(Path(os.environ['S'])/'equip')
def expect_error(f):
    try: f()
    except AssertionError: return
    raise AssertionError('negative control passed')

with TemporaryDirectory(dir=D) as td:
    temp=Path(td)
    seed=temp/'seed'
    seed.mkdir()
    git(seed,'init','-q')
    for sub in ['tests','src/sample','src/second','src/third']:
        (seed/sub).mkdir(parents=True)
        if sub.startswith('src'):
            (seed/sub/'__init__.py').write_text('def answer(): return 3\n')
    (seed/'tests/test_contract.py').write_text('from sample import answer\ndef test_answer(): assert answer()==3\n')
    (seed/'tests/test_flowguard_intent.py').write_text('def test_flowguard_intent(): pass\n')
    git(seed,'add','.')
    git(seed,'commit','-qm','Synthetic source')
    tree=git(seed,'rev-parse','HEAD^{tree}').decode().strip()
    data=[]
    for side,venv,code in [('bare',D/'bare',None),('reference',D/'reference',WORK/'audit/authcheck/old-src'),
                            ('earlier',D/'earlier',WORK/'audit/discovery/pre-src')]:
        folder=temp/side
        folder.mkdir()
        root=folder/'project'
        archive(seed,root,tree)
        env=environment(folder,root,venv,code)
        check_python(folder,root,env,code)
        paths=[str(root/'src'),str(WORK/'audit/frozen-checks')]
        if code:paths.insert(0,str(code))
        env.update(PYTHONPATH=os.pathsep.join(paths),EXPECTED_FG=str(code or ''),STAMP=str(folder/'stamp.json'))
        params=['-p','flowguard.intent.plugin'] if code else ['--ignore=tests/test_flowguard_intent.py']
        rc=run(folder,root,root,env,'probe',['python','-B','-m','pytest','-p','observe_native','-q',*params])
        assert rc==0
        data.append(json.loads((folder/'stamp.json').read_text()))
        print(side,data[-1]['collected'],data[-1]['bad_source'],data[-1]['start']['plugins'])
        expect_error(lambda:run(folder,root,root,{**env,'DATABASE_URL':'x'},'never',['python','-V']))
        (root/'frontend').mkdir()
        expect_error(lambda:run(folder,root,root/'frontend',env,'never',['npm','run','test:unit']))
    assert compare(*data)['bare_project_passed']==1
    import copy
    wrong=copy.deepcopy(data)
    for active in wrong[1:]:
        active['selected']=[('auto' if k=='self' else k,n) for k,n in active['selected']]
    try:compare(*wrong)
    except ValueError:pass
    else:raise AssertionError('Missing project sentinel accepted as another tool check')
    assert all(not r['errors'] and not r['bad_source'] for r in data)
    print('Matched ordinary results and protected controlled fixtures.')

