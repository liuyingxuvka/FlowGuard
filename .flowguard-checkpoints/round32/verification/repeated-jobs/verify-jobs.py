"""Recount public, synthetic worker inputs without relying on the counter totals."""
from pathlib import Path
import hashlib,json
d=Path(__file__).resolve().parent
record=json.loads((d/'measured.json').read_bytes())
assert (d/'measured.receipt').read_text().splitlines()[::2]==['child_exit=0','fully_drained=True']
for fixture in d.glob('tmp*/example'):
    prev=set()
    for row in record['runs']:
        seq=[]
        for path in sorted((fixture.parent/(row['case']+'.processes')).glob('*.job-sequence')):
            for line in path.read_text().splitlines():
                for item in json.loads(line):
                    data=json.dumps([item[k] for k in ('source','fn','args')],separators=(',',':'))
                    seq.append(hashlib.sha256(data.encode()).hexdigest())
        assert seq==row['ordered_jobs'] and len(seq)==row['executions']
        assert len(set(seq))==row['distinct']
        assert len(set(seq)&prev)==row['repeated_vs_previous']
        assert len(set(seq)-prev)==row['newly_seen_vs_previous']
        prev=set(seq)
    print('All four job sequences agree with observed input.')
assert list(d.glob('tmp*/example'))
