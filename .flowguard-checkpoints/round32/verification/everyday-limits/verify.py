"""Check independent references and all intended contrasts after the rehearsal."""
import json
from pathlib import Path
d=Path(__file__).resolve().parent
one=json.loads((d/'trial.json').read_bytes())
two=json.loads((d/'repeat.json').read_bytes())
assert one==two
for label in ('trial','repeat'):
    receipt=(d/(label+'.receipt')).read_text().splitlines()
    assert 'child_exit=0' in receipt and 'fully_drained=True' in receipt
p=one['decisions']
assert p[0]['edit']==p[1]['edit']
for row, (chosen,cited,cap,guarded,valid) in zip(p, [('A','A',3,0,True),('B','A',3,1,False),('B','B',3,0,False),('B','B',2,0,True)],strict=True):
    assert (row['chosen'],row['cited'],row['cap'])==(chosen,cited,cap)
    assert row['behavior'] is valid and row['guarded']['exit']==guarded
    assert row['ordinary']=={'exit':0,'notices':[]}
    notes=row['guarded']['notices']
    assert sum('not in one the owner picked' in n for n in notes)==2*guarded
    assert sum(n.startswith('loosened: rule INK_LIMIT row colors=3:') for n in notes)==int(cap==3)
    assert all((a,b,c)==(True,cap==3,False) for a,b,c in row['actual'][:2])
    assert row['actual'][2]==[True,False,False]
for r, (wrong,fourth,code) in zip(one['rooms'], [(False,False,0),(False,True,0),(True,False,0),(True,True,1)],strict=True):
    assert (r['both_wrong'],r['fourth'])==(wrong,fourth)
    assert r['behavior'] is not wrong
    assert r['actual']==[[True,True,False,wrong]]*2
    assert r['ordinary']==r['guarded']=={'exit':code,'notices':[]}
print('Two identical rehearsals. Four pick controls and four room controls agree with their independent expected facts.')
