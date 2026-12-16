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

import view_detail as view
FAMILIES=set("pair writer values same changed-alone source rule flow test ledger delete columns ondelete labels uncreated copies declarations writers".split())
MARKERS={'flowguard:not-compared:'+s for s in ('scope','unfinished','review')}

def printed(row,rec,where):
    kind=row['kind']
    name=row['name']
    out=[kind+': '+row['text']+(' -> '+row['step'] if row['step'] else '')]
    for reason in row['detail']:
        if kind=='not compared':
            if reason in MARKERS or reason.startswith('flowguard:not-compared:tests='):continue
            if (rec.get('function_tests') or {}).get(row['function']) and reason.endswith('its calls are not recorded'):
                reason=reason.replace('its calls are not recorded','its inputs and results were not recorded for sealed replay')
        if kind=='before' and name.startswith('same:') and row['function'] not in row['places']:
            pair=row['function'].partition(':')[2]
            if ':' in pair.partition('|')[2] and reason=='this change edits '+pair:
                reason='this change touches a file in this agreement'
        out.append('    '+reason)
    out.extend('    at '+s for s in dict.fromkeys(row['places'] or [where.get(row['function'])]) if s)
    if name.partition(':')[0] in FAMILIES:out.append('    finding '+name)
    return tuple(out+view.attached_tests(row,rec))

def inferred(root,rows):
    path=root/'.flowguard/cache/map.sqlite'
    ids={r['function'] for r in rows if r['function'] and not r['places']}
    if not ids or not path.is_file():return {}
    assert path.resolve()==path
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("SELECT name FROM sqlite_master WHERE name='node'").fetchone():return {}
        return {ident:f"{name}:{n} {qual}" for ident in ids for name,n,qual in
                db.execute('SELECT file,line,qual FROM node WHERE id=?',(ident,)) if name and n}

def rank(row):
    if row['kind']=='not compared':
        detail=row['detail']
        if 'flowguard:not-compared:scope' in detail or 'map checks did not report to this vitest run' in detail:return 0
        if 'flowguard:not-compared:review' in detail:return 1
        if 'ran in no test of this run' in detail:return 2
    return 3

def inspect_body(rec,lines,where):
    view.require_extra_details(rec,lines)
    expected=[]
    identifiers=set()
    backlog=[]
    for row in sorted(rec['lines'],key=rank):
        if row['name']=='standing backlog':
            backlog.append(row)
            continue
        expected.append(printed(row,rec,where))
        if row['kind']=='before':identifiers.add(row['name'])
        if row['kind']=='known':
            identifiers.update(d[9:] for d in row['detail'] if d.startswith('finding: '))
    assert len(backlog)<=1
    kinds={row['kind'] for row in rec['lines']}|{'red','changed','recorded','loosened','before','not compared','not checked in this run','impact','known','known fixed?','resolved'}
    prefix=tuple(k+': ' for k in sorted(kinds))
    saved=[]
    found=[]
    for i,s in enumerate(lines):
        if not s.startswith(prefix):continue
        if s.startswith('before: standing backlog: '):
            saved.append(i);continue
        j=i+1
        while j<len(lines) and lines[j].startswith('    '):j+=1
        found.append(tuple(lines[i:j]))
    assert expected==found, 'different, missing or reordered displayed finding'
    assert len(saved)<=len(backlog)
    if backlog:
        listing,legacy=json.loads(backlog[0]['detail'][0])
        left=[(n,t) for n,t in listing if n not in identifiers]
        assert bool(saved)==bool(left or legacy.get('total'))
        if saved:
            idx=saved[0];title=lines[idx]
            view.legacy_total(lines,idx,legacy,left,backlog[0]['detail'])
            if left:assert re.search(r'\b'+str(len(left))+r' open structure issues?\b',title)
            assert title.endswith(' -> '+backlog[0]['step'])
            labels=[f'    {n}: '+re.sub(r'\s*->\s*',': ',re.sub(r'\s*[\r\n]+\s*',' ',t)) for n,t in left]
            assert lines[idx+1:idx+1+len(labels)]==labels

def verify(folder,root,label,before):

    _,scope,run=SLOTS[label]
    rec=saved(root,label)
    assert rec==before
    assert rec and rec['stamp'] is not None and rec['run']==run and rec['scope']==scope
    assert not rec.get('started')
    full=(folder/(label+'-full.out')).read_text().splitlines()
    output=(folder/(label+'.out')).read_text().splitlines()
    heading='FlowGuard '+rec['version']+' last run: '+run+' at '
    headers=[i for i,s in enumerate(full) if s.startswith(heading)]
    assert len(headers)==1
    view.same_heading(full[headers[0]],rec)
    view.visible_flags(output,rec)
    assert full[headers[0]+1]==rec['title'] and rec['title'] in output
    assert type(rec['lines']) is list and all(row['kind'] and 'name' in row for row in rec['lines'])
    status=int((folder/(label+'.status')).read_bytes())
    reds=sum(row['kind']=='red' for row in rec['lines'])
    assert status==int(bool(reds))
    if rec['title'].startswith('FlowGuard '):
        assert re.search(r'\): '+str(reds)+r' red\b',rec['title'])
    end=next((n for n in range(headers[0]+2,len(full)) if re.match(r'^FlowGuard .* last run: ',full[n])),len(full))
    inspect_body(rec,full[headers[0]+2:end],inferred(root,rec['lines']))
    assert output.count(rec['title'])==1
    with (folder/(label+'.observed')).open('x') as out:
        json.dump({k:rec[k] for k in ('scope','run','lines','ignored','compared')}|dict(title=rec['title'],extra={k:rec.get(k) for k in ('function_tests','tests_line','untested_edits','ignored_entries','pytest_internal_errors')}),out,sort_keys=True)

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
        raw=(folder/(label+'.out')).read_text().splitlines()
        assert raw.count(seen['title'])==1
        block=[line if line!=seen['title'] else view.proper_title(line) for line in raw]
        daily=Counter(s for s in block
                      if s.startswith(('red:','changed:','loosened:')))
        data.append((status,Counter(map(sig,lines)),full,daily,seen['ignored'],seen['compared'],len(block),Counter(block),block,seen['extra'],lines))
    r,c=data
    def counts(i):return (sum((r[i]-c[i]).values()),sum((c[i]-r[i]).values()))
    return dict(status=[r[0],c[0]],identity_delta=counts(1),line_delta=counts(2),critical_daily_delta=counts(3),
                ignored=[r[4],c[4]],compared_equal=r[5]==c[5],daily_sizes=[r[6],c[6]],daily_delta=counts(7),daily_order=r[8]==c[8],details_equal=r[9]==c[9],finding_order=r[10]==c[10],identical=r==c)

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

