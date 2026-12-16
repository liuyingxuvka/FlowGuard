"""Pair fresh run records with their full reports. Keep all source text in the private trial area."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3, json, re, sys
if not __debug__:raise RuntimeError("No unchecked claims")
SLOTS={'static':('last_lines:static','static','check --static'),'check':('last_lines','repo','check')}

def saved(root,label):
    path=root/'.flowguard/cache/task.sqlite'
    if not path.exists():return None
    assert path.resolve()==path and path.is_file()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute('SELECT v FROM meta WHERE k=?',(SLOTS[label][0],)).fetchone()
    return json.loads(row[0]) if row else None

def verify(folder,root,label):
    _,scope,run=SLOTS[label]
    rec=saved(root,label)
    assert rec and rec['stamp'] is not None and rec['run']==run and rec['scope']==scope
    assert not rec.get('started')
    full=(folder/(label+'-full.out')).read_text().splitlines()
    output=(folder/(label+'.out')).read_text().splitlines()
    heading='FlowGuard '+rec['version']+' last run: '+run+' at '
    headers=[i for i,s in enumerate(full) if s.startswith(heading)]
    assert len(headers)==1
    assert full[headers[0]+1]==rec['title'] and rec['title'] in output
    assert type(rec['lines']) is list and all(row['kind'] and 'name' in row for row in rec['lines'])
    status=int((folder/(label+'.status')).read_bytes())
    if any(row['kind']=='red' for row in rec['lines']):assert status==1
    with (folder/(label+'.observed')).open('x') as out:
        json.dump({k:rec[k] for k in ('scope','run','lines','ignored','compared')},out,sort_keys=True)

def compare(root,label):
    data=[]
    for side in ('reference','candidate'):
        folder=root/side
        status=int((folder/(label+'.status')).read_bytes())
        seen=json.loads((folder/(label+'.observed')).read_bytes())
        assert (seen['scope'],seen['run'])==SLOTS[label][1:]
        lines=seen['lines']
        sig=lambda row:(row['kind'],row['name'],row['function'])
        full=Counter(json.dumps(line,sort_keys=True) for line in lines)
        daily=Counter(s for s in (folder/(label+'.out')).read_text().splitlines()
                      if s.startswith(('red:','changed:','loosened:')))
        data.append((status,Counter(map(sig,lines)),full,daily,seen['ignored'],seen['compared']))
    r,c=data
    def counts(i):return (sum((r[i]-c[i]).values()),sum((c[i]-r[i]).values()))
    return dict(status=[r[0],c[0]],identity_delta=counts(1),line_delta=counts(2),critical_daily_delta=counts(3),
                ignored=[r[4],c[4]],compared_equal=r[5]==c[5],identical=r==c)

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from proof import confirm
    root=Path(sys.argv[1])
    assert root.name in ('A-cli','B-cli')
    confirm(root,('reference','candidate'))
    findings={k:compare(root,k) for k in SLOTS}
    print(json.dumps(findings,sort_keys=True))
    if not all(row['identical'] for row in findings.values()):
        raise SystemExit('Changes detected. Review every difference before acceptance.')

