import json,runpy,sys
from pathlib import Path
root=Path(__file__).resolve().parent
p=runpy.run_path(str(root.parents[1]/'proof/gate-preflight/dynamic-preflight.py'))
a,b=[json.loads((root/x/'arm.json').read_text()) for x in sys.argv[1:]]
assert a['interpreter']==b['interpreter'] and a['committed_source']==p['REFERENCE'] and b['committed_source']!=p['REFERENCE']
disposable={'.flowguard':'directory','.flowguard/cache':'directory','tests/intent':'directory',
            '.flowguard/cache/.gitignore':'file','.flowguard/cache/map.sqlite':'file','.flowguard/cache/task.sqlite':'file'}
for k in a['runs']:
    r1,r2=a['runs'][k],b['runs'][k]
    assert r1['argv']==r2['argv'] and r1['fixture']==r2['fixture'] and r1['exit']==r2['exit']==0
    if k=='init':
        print(k,p['compare_init'](root,{'runs':{'init':{'disposable_additions':disposable}}},r1,r2))
        continue
    body=[p['measure'](root,{'extraction':'line-span' if 'span' in r else 'whole'},r,{'newlines':'lf','terminal_lf':'exclude-one'}) for r in (r1,r2)]
    if k in ('dirty_demo','clean_demo','clean_fresh'):
        expected=2 if k=='dirty_demo' else 0
        for txt,counts in body:
            assert p['red_count'](txt)==expected
            if k=='dirty_demo':
                assert r1['native_exit']==r2['native_exit']==0 and r1['guard_exit']==r2['guard_exit']==1
        if k=='dirty_demo':
            assert [x.split(b':',1)[1].split()[0] for x in body[1][0].splitlines() if x.startswith(b'red:')] == [b'ledger:',b'same']
    print(k,[metrics for txt,metrics in body])
