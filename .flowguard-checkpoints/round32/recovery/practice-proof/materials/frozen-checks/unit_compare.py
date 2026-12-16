"""Local unit-run comparison. Never print project names, test contents or failure text."""
from pathlib import Path
from collections import Counter
import re
import json
if not __debug__:raise RuntimeError('Refusing unchecked evidence')

def examine(text, exitcode):
    clean = re.sub(r'\x1b\[[0-9;]*m', '', text)
    lines=clean.splitlines()
    def table(name):
        [row]=[line.strip() for line in lines if re.match(r'^\s*'+name+r'\s+\d+', line)]
        parts = re.findall(r'(\d+)\s+(failed|passed|skipped|todo|pending)',row)
        sums={kind:int(n) for n,kind in parts}
        [total]=re.findall(r'\((\d+)\)',row)
        assert int(total)>0 and len(parts)==len(sums) and sum(sums.values())==int(total)
        return sums
    files,tests=table('Test Files'),table('Tests')
    assert not re.search(r'backend/tests/integration/|tests/integration/|\bUnhandled (?:Rejection|Errors?)\b',clean,re.I)
    bad=Counter(m[1].strip() for line in lines if (m:=re.match(r'^\s*FAIL\s+(.+)',line)))
    assert sum(bad.values())==tests.get('failed',0)
    assert all('.test.' in key or '.spec.' in key for key in bad)
    assert exitcode==int(bool(bad)) and files.get('failed',0)<=sum(bad.values())
    assert 0<files.get('passed',0)<=tests.get('passed',0)
    # Do not interpret numeric durations. Compare the class on the failing assertions.
    errors=Counter(re.findall(r'^\s*(?:⎯+ )?([A-Za-z_]+Error|Error):\s*(Test timed out)?',clean,re.M)) if bad else Counter()
    return files,tests,bad,errors

SESSION='node_modules/.cache/flowguard/session.test.mjs'
SESSION_CASE=('FlowGuard execution side','passed',())


def compare(group,*,session=False):
    assert len(group)==3
    a,b,c=group
    assert b==c and a[2:]==b[2:]
    counts={}
    for label,raw,active in zip(('files','tests'),a,b):
        assert raw.get('skipped',0)==active.get('skipped',0)+1
        normalized=Counter(raw)
        normalized['skipped']-=1
        normalized['passed']+=1+int(session)
        assert normalized==Counter(active)
        counts[label]=[raw,active]
    counts['same_failed_cases']=sum(a[2].values())
    return counts

def measure(root,side,slot):
    assert slot in ('backend','frontend')
    base=root/side
    raw=(base/(slot+'.out')).read_text(errors='replace')
    status=int((base/(slot+'.status')).read_text())
    files,cases,failures=verified_rows(json.loads((base/(slot+'.cases')).read_bytes()),side=='bare')
    assert 'flowguard.static.test.mjs' in files
    if side=='bare':
        assert 'not installed' in raw
    else:
        assert 'FlowGuard ' in raw and 'FlowGuard is not installed' not in raw
    rows=examine(raw,status)
    assert len(files)==sum(rows[0].values()) and sum(cases.values())+1==sum(rows[1].values())
    assert sum(rows[2].values())==failures
    return rows

def verified_rows(record, bare):
    assert record['errors']==0
    files=set()
    cases=Counter()
    static=[]
    failures=0
    for mod in record['files']:
        path=mod['file']
        assert path and not path.startswith(('../','/')) and path not in files
        assert 'tests/integration/' not in path
        files.add(path)
        if path==SESSION:
            assert not bare and mod['status']=='passed' and len(mod['tests'])==1
            title,status,errors=mod['tests'][0]
            assert (title,status,tuple(errors))==SESSION_CASE
        for title,status,errors in mod['tests']:
            assert status in ('passed','skipped','failed')
            assert title
            if path=='flowguard.static.test.mjs':
                static.append((status,'not installed' in title.lower()))
                continue
            cases[(path,title,status,tuple(errors))]+=1
            failures+=status=='failed'
    assert static==[('skipped',True) if bare else ('passed',False)]
    assert cases
    return files,cases,failures


def match_records(reports,summaries):
    assert len(reports)==len(summaries)==3
    kept=[]
    for i,(report,(file_summary,total,bad,_)) in enumerate(zip(reports,summaries)):
        files,counts,errors=verified_rows(report,i==0)
        assert len(files)==sum(file_summary.values()) and sum(counts.values())+1==sum(total.values())
        assert sum(bad.values())==errors
        assert sum(n for (_,_,s,_),n in counts.items() if s=='passed')+int(i!=0)==total.get('passed',0)
        if SESSION in files:
            # This exact module is generated in an untracked location by the adapter.
            # Keep the active pair identical, and never discard ordinary tests with a similar title.
            assert i>0
            assert counts.pop((SESSION,*SESSION_CASE))==1
            files.remove(SESSION)
        kept.append((files,counts))
    assert kept[0]==kept[1]==kept[2]
    status=[any(mod['file']==SESSION for mod in r['files']) for r in reports]
    assert not status[0] and status[1]==status[2]
    compare(summaries,session=status[1])
    return sum(kept[0][1].values())


def controls():
    rows=' Test Files  1 failed | 12 passed (13)\n Tests  1 failed | 49 passed (50)\n FAIL x.test.ts > a\nError: Test timed out'
    first=rows.replace('12 passed','11 passed | 1 skipped').replace('49 passed','48 passed | 1 skipped')
    b=examine(rows,1)
    a=examine(first,1)
    assert compare([a,b,b])['same_failed_cases']==1
    for wrong in [rows.replace('> a','> b'),rows.replace('50','51'),rows+' \n Unhandled Error',
                  rows.replace('Test timed out','Bad assertion'),rows.replace('FAIL','')]:
        try:compare([a,b,examine(wrong,1)])
        except (AssertionError,ValueError):pass
        else:raise AssertionError('False equivalence')
    print('Synthetic status comparison and 5 negatives passed')

if __name__=='__main__':
    import sys
    if len(sys.argv)==1:controls()
    else:
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from proof import confirm
        where=Path(sys.argv[1])
        assert where.name=='A'
        confirm(where)
        result={}
        for slot in ('frontend','backend'):
            seq=('bare','reference','candidate')
            logs=[measure(where,k,slot) for k in seq]
            records=[json.loads((where/k/(slot+'.cases')).read_bytes()) for k in seq]
            matched=match_records(records,logs)
            injected=any(mod['file']==SESSION for mod in records[1]['files'])
            result[slot]=compare(logs,session=injected)
            result[slot]['verified_cases']=matched
            result[slot]['observed_adapter_tests']=int(injected)
        confirm(where)
        print(json.dumps(result,sort_keys=True))

