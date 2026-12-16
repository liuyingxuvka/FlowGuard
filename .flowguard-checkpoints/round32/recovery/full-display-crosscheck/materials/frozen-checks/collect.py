"""No-harm rehearsals. Explicit inputs only, no comparison or approval from mere return codes."""
from pathlib import Path
import json
import sys
import os
import hashlib
if not __debug__:
    raise RuntimeError("Refusing to run the evidence collector without its checks.")
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import (ROOT, WORK, verified, git, clean, archive, environment, run, application, node, check_python)
from unit_compare import measure
from verify_query import saved,verify
from source_proof import footprint

def validated(inp):
    spec=json.loads(inp.read_bytes())
    assert hashlib.sha256(inp.read_bytes()).hexdigest()==os.environ['APPROVED_RUN']
    assert spec['trees']=={'A':'5a5bb99e110aba7b0af5e794108384369fcb06d2',
                            'B':'84f831d2a45b72fd17a139f9bee3b27ab1739ff2'}
    assert spec['reference']=='1978ef770b86001ab427941ea8888c304fefbe3d'
    paths=[Path(spec['sources'][name]) for name in ('reference','candidate')]
    for p,name in zip(paths,('reference','candidate')):
        assert p.is_absolute() and p.resolve()==p and p.is_relative_to(WORK)
        assert git(p,'rev-parse','HEAD').decode().strip()==spec[name]
        assert not git(p,'status','--porcelain')
    required={f.relative_to(ROOT).as_posix() for f in [*ROOT.glob('*.py'),ROOT/'witness.mjs',
                                                         ROOT/'child_evidence/sitecustomize.py',ROOT/'scan_only/sitecustomize.py']}
    assert set(spec['scripts'])==required
    for name,hash_ in spec['scripts'].items():
        p=ROOT/name
        assert p.is_relative_to(ROOT) and p.resolve()==p and hashlib.sha256(p.read_bytes()).hexdigest()==hash_
    return spec

def capture(path,job,arm):
    assert not {'DATABASE_URL','CENTRAL_DATABASE_URL','FLOWGUARD_PYTHON'} & os.environ.keys()
    assert arm in ('bare','reference','candidate') and job in ('A','B','A-cli','B-cli')
    base=verified(path)
    spec=validated(base/'plan.json')
    cohort=job[0]
    source=verified(Path(spec['input'][cohort]))
    expected=Path(spec['sources'][arm]) if arm!='bare' else None
    target=verified(Path(spec['environments'][arm]))
    assert target.name==arm and len(set(spec['environments'].values()))==3
    fingerprint=(spec['dependencies'],spec['environment_hashes'][arm])
    assert footprint(target,expected)==fingerprint
    folder=base/job/arm
    folder.mkdir(mode=0o700,parents=True)
    root=folder/'project'
    archive(source,root,spec['trees'][cohort])
    env=environment(folder,root,target,expected)
    if cohort=='A':env['PYTHONSAFEPATH']='1'
    check_python(folder,root,env,expected)
    if job=='A':
        node(folder,root,env,expected)
        for slot in ('backend','frontend'):measure(folder.parent,arm,slot)
    elif job=='B':
        application(folder,root,env,expected)
    else:
        assert expected
        if job=='A-cli':
            # Both implementations return before pytest for an empty declaration set in a clean checkout.
            # This is a hard stop, never substitute a different test command or omit a case.
            assert not os.path.lexists(root/'backend/.env')
            cfg=__import__('tomllib').loads((root/'pyproject.toml').read_text())
            assert cfg['tool']['flowguard'].get('intent','tests/intent')=='tests/intent'
            assert not (root/'tests/intent').exists() or not any((root/'tests/intent').rglob('*.py'))
            assert not os.path.lexists(root/'.flowguard/cache/task.sqlite')
            env.update(PYTHONSAFEPATH='1',PYTHONPATH=str(ROOT/'scan_only'))
        if job=='B-cli':
            env['PYTHONPATH']=os.pathsep.join([str(expected),str(root/'src')])
        for label,params in [('static',['check','--static']),('check',['check'])]:
            assert saved(root,label) is None
            for command,opts in ((label,params),(label+'-full',['show','--last','--full'])):
                if job=='A-cli':
                    audit=folder/(command+'.audit')
                    env['SCAN_RECEIPT']=str(audit)
                status=run(folder,root,root,env,command,['python','-B','-m','flowguard']+opts)
                if job=='A-cli':
                    assert audit.read_text().splitlines()==['active']
                    assert not os.path.lexists(root/'.flowguard/cache/check-output.txt')
                assert status in (0,1) if command==label else status==0
                if command==label:
                    before=saved(root,label)
                    assert before and before.get('stamp') is not None
            verify(folder,root,label,before)
    clean(root)
    assert footprint(target,expected)==fingerprint
    validated(base/'plan.json')
    from proof import seal
    seal(folder)
    print(job,arm,'sealed for comparison')

if __name__=='__main__':
    assert __debug__
    capture(Path(sys.argv[1]),sys.argv[2],sys.argv[3])

