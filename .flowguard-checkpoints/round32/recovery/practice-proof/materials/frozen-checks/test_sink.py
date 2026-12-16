"""Offline positive/negative controls of the external test observer, with no application files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json,os,subprocess,sys,shutil
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import WORK, ROOT, environment, run, git, saw_static, verified
from unit_compare import measure, compare,match_records
D=verified(Path(os.environ['S'])/'equip')
modules=WORK/'audit/winreports/vitest/node_modules'
assert (modules/'vitest/vitest.mjs').is_file()
ref=WORK/'audit/authcheck/old-src'
old=WORK/'audit/discovery/pre-src'
with TemporaryDirectory(dir=D) as td:
    temp=Path(td)
    info={}
    collection=[]
    for side,venv,code in [('bare',D/'bare',None),('reference',D/'reference',ref),
                           ('candidate',D/'earlier',old)]:
        folder=temp/side
        folder.mkdir()
        root=folder/'project'
        pkg=root/'frontend'
        pkg.mkdir(parents=True)
        git(root,'init','-q')
        (pkg/'package.json').write_text(json.dumps(dict(type='module',scripts=dict(test='vitest run'))))
        (pkg/'control.test.mjs').write_text('import {test,expect} from "vitest"; test("checks sum",()=>expect(1+2).toBe(3))\n')
        (root/'.gitignore').write_text('node_modules/\n.flowguard/cache/\n')
        bootstrap=environment(folder,root,D/'reference',ref)
        subprocess.run(['python','-B','-c',"""
from flowguard.intent.cli import _npm_check
from pathlib import Path
from types import SimpleNamespace
p=Path.cwd()
_npm_check(SimpleNamespace(root=p,rel=lambda v:v.relative_to(p).as_posix()),p/'frontend/package.json')
"""],check=True,cwd=root,env=bootstrap)
        assert (pkg/'flowguard.static.test.mjs').exists()
        git(root,'add','.')
        git(root,'commit','-qm','Synthetic observer self-check')
        shutil.copytree(modules,pkg/'node_modules',symlinks=True,ignore=shutil.ignore_patterns('.cache','.vite'))
        env=environment(folder,root,venv,code)
        record=folder/'frontend.cases'
        observed=folder/'frontend.python'
        env.update(CASE_LIST=str(record),OBSERVED_PYTHON=str(observed), CI='1',
                   NODE_OPTIONS='--import='+(ROOT/'witness.mjs').as_uri(),
                   PYTHONPATH=str(ROOT/'child_evidence'))
        result=run(folder,root,pkg,env,'frontend',['npm','test'])
        print(side,'exit',result,'cases',record.is_file(),'witness',observed.is_file(),flush=True)
        if result or not observed.is_file():
            print((folder/'frontend.out').read_text()[:800])
        assert result==0
        saw_static(observed,venv,code)
        try:saw_static(observed,venv,None if code else ref)
        except AssertionError:pass
        else:raise AssertionError('Wrong interpreter accepted')
        info[side]=measure(temp,side,'frontend')
        collection.append(json.loads(record.read_bytes()))
    summary=list(info.values())
    assert compare(summary,session=True)['same_failed_cases']==0
    assert match_records(collection,summary)==1
    print('Verified every ordinary test, tool state and imported source in the synthetic run.')

