from pathlib import Path
import json,sys,runpy,hashlib
from collections import Counter
w=Path(__file__).resolve().parent
d=Path(sys.argv[1]).resolve()
arm=sys.argv[2]
assert arm in ('ordinary','deep')
module=runpy.run_path(str(w/'d3-exact.py'))
native=module['load_arm'](d/arm,int((d/(arm+'.exit')).read_text()),arm=='deep')
assert native==json.loads((d/(arm+'-extracted.json')).read_bytes())
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
receipt=(d/(arm+'.receipt')).read_text().splitlines()
assert 'fully_drained=True' in receipt and f"child_exit={native['command_exit']}" in receipt
probe_summary=[]
for name,item in native['results'].items():
    p=item['payload']
    probe_summary.append(dict(id=name,rule=item['rule'],verdict=item['verdict'],kind=p['kind'],
                              counts={k:len(p[k]) for k in ('red','grey','before','anchor_before','sites') if isinstance(p.get(k),list)},
                              mutants=p.get('mutants'),payload_digest=digest(p)))
summary=dict(pin=module['PIN'],deep=arm=='deep',command_exit=native['command_exit'],
             intent_exit=native['attempt']['exit'],ordinary_statuses=Counter(native['native'].values()),
             ordinary_digest=digest(native['native']),lines=Counter(l['kind'] for l in native['lines']),
             ignored=len(native['ignored_entries']),intent=probe_summary,fully_drained=True)
(d/(arm+'-counts.json')).write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(summary['ordinary_statuses'],len(probe_summary),summary['lines'])
