from pathlib import Path
from collections import Counter
from hashlib import sha256
import json
d=Path(__file__).resolve().parent
raw=[]
for name in ('original','draft'):
    label='counted-'+name+'.json'
    report=json.loads((d/label).read_bytes())
    base=json.loads((d/(name+'.json')).read_bytes())
    assert report['doc']==report['quote']
    for kind in ('doc','quote'):
        assert report[kind]['counts']==base[kind]['counts']
        for entry in report[kind]['rows']:
            lines=entry.pop('response_lines')
            assert entry.pop('response_hash')==sha256(('\n'.join(lines)+'\n').encode()).hexdigest()
            assert not entry['matches'] and entry['rank'] is None
            entry['word_matches']=[ln for ln in lines if 'cards.py:' in ln]
        assert Counter(tuple(r['word_matches']) for r in report[kind]['rows'])=={():36,('cards:make_card cards.py:1',):6}
        assert [{k:v for k,v in r.items() if k!='word_matches'} for r in report[kind]['rows']]==base[kind]['rows']
    raw.append(report['doc']['rows'])
for old,new in zip(*raw, strict=True):
    assert old.pop('map_miss') and not new.pop('map_miss') and old==new
print('42 distinct inputs per source, no silent answer, 6 word overlaps, zero ranked targets, map-miss line 42 -> 0.')
