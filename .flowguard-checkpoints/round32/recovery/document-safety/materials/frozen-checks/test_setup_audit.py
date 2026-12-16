"""Generated test material only. No private source is read by this test."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from setup_audit import trial,require_setup,git,changes,snap,WORK,verified

def expect_bad(operation):
    try:operation()
    except (AssertionError,ValueError):return
    raise AssertionError('Unexpected write accepted')
with TemporaryDirectory(dir=verified(Path(os.environ['S'])/'equip')) as location:
    temp=Path(location)
    seed=temp/'seed'
    seed.mkdir()
    git(seed,'init','-q')
    (seed/'pyproject.toml').write_text('[tool.flowguard]\n[tool.pytest.ini_options]\naddopts = "-ra -p flowguard.intent.plugin"\n')
    (seed/'AGENTS.md').write_text('# Handwritten\n<!-- flowguard:start -->\nOld instructions\n<!-- flowguard:end -->\n# Keep\n')
    (seed/'app.py').write_text('def demo(): return 1\n')
    (seed/'tests').mkdir()
    (seed/'tests/test_flowguard_intent.py').write_text('"""Fail when declared FlowGuard intent was not collected."""\n\ndef test_flowguard_intent(request):\n    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n')
    (seed/'CLAUDE.md').write_text('@AGENTS.md\n')
    (seed/'.github').mkdir()
    (seed/'.github/copilot-instructions.md').write_text('Keep.\n')
    git(seed,'add','.')
    git(seed,'commit','-qm','Synthetic setup')
    tree=git(seed,'rev-parse','HEAD^{tree}').decode().strip()
    baseline=snap(seed)
    for arm,checkout in [('earlier','discovery/pre-src')]:
        record=trial(temp/arm,seed,tree,temp.parent/arm,WORK/'audit'/checkout)
        assert record['changes']==dict(optional_loader=1,optional_marker=1,required_plugin_removed=1,instruction_block=1)
        root=temp/arm/'project'
        for f in ['AGENTS.md','CLAUDE.md','.github/copilot-instructions.md','pyproject.toml','app.py']:
            path=root/f
            data=path.read_bytes()
            path.write_bytes(data+b'# Extra hand edit\n')
            expect_bad(lambda:changes(root,baseline,snap(root)))
            path.write_bytes(data)
        initial=snap(root)
        kinds=record['changes']
        expect_bad(lambda:require_setup(root,initial,{},False))
        wrong=initial|{'conftest.py':(0,b'wrong content')}
        expect_bad(lambda:require_setup(root,wrong,kinds,False))
        wrong=initial|{'backend/flowguard.static.test.mjs':(0,b'title only'),
                       'frontend/flowguard.static.test.mjs':(0,b'title only')}
        expect_bad(lambda:require_setup(root,wrong,kinds,True))
        instructions=root/'AGENTS.md'
        instructions.write_bytes(instructions.read_bytes().replace(b'<!-- flowguard:start -->',b'<!-- flowguard:start -->\nwrong'))
        expect_bad(lambda:require_setup(root,snap(root),kinds,False))
        print(arm,len(kinds),record['repeat_delta'],'9 negatives')

