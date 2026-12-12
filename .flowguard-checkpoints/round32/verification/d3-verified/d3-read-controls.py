from pathlib import Path
import sys,runpy,subprocess,json
w=Path(__file__).resolve().parent
control=Path(sys.argv[1])
m=runpy.run_path(str(w/'d3-exact.py'))
load=m['load_arm']
def git(d,*args):
    return subprocess.check_output(['git','-C',str(d),*args]).decode().strip()
base=git(control/'seed','rev-parse','HEAD')
def checkout(d):
    assert git(d,'rev-parse','HEAD')==base and git(d,'rev-parse','--is-shallow-repository')=='false'
    assert git(d,'status','--porcelain') in ('','M src/sample/policy.py')
load.__globals__.update(PIN=base,verify_checkout=checkout)
summary=json.loads((control/'summary.json').read_text())
for case,(ordinary,deep) in {'unchanged':(0,0),'indirect':(0,1),'direct':(1,1)}.items():
    expected=summary[case]['expected_control']
    assert [r[0] for r in expected]==[ordinary,deep]
    pair=m['pair'](load(control/(case+'-ordinary'),ordinary,False),load(control/(case+'-deep'),deep,True))
    for arm,code in (('ordinary',ordinary),('deep',deep)):
        red=[item for item in pair[arm]['lines'] if item['kind']=='red']
        assert bool(red)==bool(code)
        if code:
            assert 'days=91' in str(red) and 'rule False, code True' in str(red), str(red)[:400]
    print(case,[ordinary,deep])
for broken in ('no-current-receipt','old-complete-receipt','without-probe','wrapper-exit-mismatch'):
    root=control/broken
    assert root.is_dir()
    try:
        load(root,int(broken=='wrapper-exit-mismatch'),True)
    except ValueError as exc:
        print(broken,str(exc).split(': ')[-1][:87])
    else:
        raise ValueError(broken)
