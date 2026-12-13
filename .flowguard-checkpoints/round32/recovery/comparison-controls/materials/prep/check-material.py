from pathlib import Path
import json,hashlib
root=Path(__file__).resolve().parent
def inventory(folder):
    return {str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob('*') if p.is_file()}
rows=[]
for line in (root/'recover.log').read_text().splitlines():
    if not line.startswith('K'):continue
    label,location=line.split()
    d=root/'exercises'/location/'practice'
    assert not (d/'desk'/'active.json').exists()
    for suffix in ['', 'seeded']:
        a,b,c=[inventory(d/(arm+suffix)) for arm in 'ABC']
        common=set(b)-set(a)
        assert len(common)==2 and 'decisions.md' in common and len([key for key in common if key.startswith('tests/')])==1,(label,common)
        assert all(a[k]==b[k]==c[k] for k in a) and all(b[k]==c[k] for k in b)
        added=set(c)-set(b)
        assert 'AGENTS.md' in added
        rows.append(dict(label=label,stage=suffix or 'seed',ordinary_count=len(a),
                         same_evidence_count=len(b),integration=sorted(added)))
assert len(rows)==14
print(len(rows),'matched preparations')
print(sorted(set(tuple(r['integration']) for r in rows)))
with (root/'inventory.json').open('x') as f: json.dump(rows,f,indent=2)
