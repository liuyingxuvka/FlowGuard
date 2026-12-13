"""Run static counters on the 7.0 Git objects and in-memory counterexamples. No product imports."""
from pathlib import Path
from copy import copy,deepcopy
from hashlib import sha1
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import offline_compare as m

def overlay(seed,updates):
    result=copy(seed)
    result.cache=dict(seed.cache)
    result.blobs=dict(seed.blobs)
    for key,val in updates.items():
        result.cache[key]=val
        result.blobs[key]=sha1(b'blob '+str(len(val)).encode()+b'\0'+val).hexdigest()
    # Internal synthetic identity only. No writes to the object store.
    result.source=result.tree=sha1(m.dumps(result.blobs).encode()).hexdigest()
    return result

def rejected(fn,token):
    try: fn()
    except ValueError as e:
        assert token in str(e), e
    else: raise AssertionError('unexpectedly accepted '+token)

def test_reference(pin):
    report,rows=m.pair(pin,pin,pin)
    assert all(not any(group.values()) for group in report['difference'].values())
    assert report['left']==report['right']
    assert report['exit']==2 and report['limits_on_right']=={
        'GW1':'pass','GW2':'pass','GW2b':'missing','GW8':'fail','GW10':'fail'}
    assert report['left']['measured']['GW1']['bytes']==4058 and report['left']['measured']['GW1']['lines']==67
    assert report['left']['measured']['GW2']['bytes']==2042 and report['left']['measured']['GW2']['lines']==10
    assert report['left']['forms']['forms-only']==59 and report['left']['forms']['forms-and-controls']==81
    assert report['left']['cli']==dict(commands=8,operations=6,**{'public-distinct':20,'public-scoped':21,
        'visible-distinct':19,'visible-scoped':20,'accepted-distinct':21,'accepted-scoped':22})
    assert len(rows)==6
    print('OK identical reference: no delta. Candidate use of the old tree stays blocked (2).')

def test_blocks(pin):
    head=b'<!-- flowguard:owner-start -->\n'; tail=b'<!-- flowguard:owner-end -->\n'
    content=b'a\nb\nc\nd\n'
    def with_owner(n,lines=content):
        extra=head+lines+b'q'*(n-len(head+tail+lines)-1)+b'\n'+tail
        assert len(extra)==n
        return overlay(pin,{m.AGENTS:pin.raw(m.AGENTS)+extra})
    assert m.static(with_owner(1045))['GW2b']['status']=='pass'
    assert m.static(with_owner(1046))['GW2b']['status']=='fail'
    assert m.static(with_owner(1045,content+b'x\n'))['GW2b']['status']=='fail'
    both=with_owner(1045)
    doubled=overlay(both,{m.AGENTS:both.raw(m.AGENTS)+head+b'h\n'+tail})
    assert m.static(doubled)['GW2b']['status']=='missing'
    stale=overlay(pin,{m.AGENTS:pin.raw(m.AGENTS).replace(b'## FlowGuard rules',b'## Dummy rules')})
    assert m.static(stale)['GW2']['status']=='missing'
    bigger=overlay(pin,{m.SKILL:pin.raw(m.SKILL)+b'x'})
    assert m.static(bigger)['GW1']['status']=='fail'
    cr=overlay(pin,{m.SKILL:pin.raw(m.SKILL).replace(b'\n',b'\r\n')})
    assert m.static(cr)['GW1']['status']=='missing'
    print('OK block bytes, line bound, duplicates, stale rule text, oversized skill and CRLF.')

def test_cli(pin):
    source=pin.raw(m.CLI)
    spot=b"    add_parser('docs')"
    assert source.count(spot)==1
    def add(statement):
        return overlay(pin,{m.CLI:source.replace(spot,spot+b'\n    '+statement)})
    added=add(b"check_parser.add_argument('--new-flag', action='store_true')")
    result,_=m.pair(pin,added,pin)
    assert result['difference']['cli']['added']==['check --new-flag']
    assert result['right']['cli']['public-distinct']==21
    scoped=add(b"check_parser.add_argument('--id')")
    assert m.cli(scoped)['counts']['public-distinct']==20 and m.cli(scoped)['counts']['public-scoped']==22
    hidden=add(b"check_parser.add_argument('--unlisted', help=argparse.SUPPRESS)")
    assert m.cli(hidden)['counts']['public-distinct']==21
    rejected(lambda: m.cli(add(b"if argv: check_parser.add_argument('--ghost')")),'uninspected parser')
    rejected(lambda: m.cli(add(b"if '--ghost' in list(argv): pass")),'unclassified option spelling')
    rejected(lambda: m.cli(add(b"commands.add_parser('unknown',aliases=['u'])")),'alias')
    print('OK CLI additions, spelling re-use, active hidden flags, nested, manual and aliased options.')

def test_forms(pin):
    key='flowguard/structure/store.py'
    raw=pin.raw(key)
    assert raw.count(b'FLOWGUARD_KEYS = {')==1
    changed=overlay(pin,{key:raw.replace(b'FLOWGUARD_KEYS = {',b"FLOWGUARD_KEYS = {'audit_extra':'a string', ")})
    report,rows=m.pair(pin,changed,pin)
    assert report['difference']['forms']['added']==['config.audit_extra']
    assert report['right']['forms']['forms-only']==60
    assert report['difference']['signature_hints']['changed']==['structure/store:FLOWGUARD_KEYS']
    assert report['exit']==2 and report['limits_on_right']['GW10']=='missing'
    review=rows['forms_right.json']
    rejected(lambda: m.inventory(changed,pin,review),'not been reviewed')
    rejected(lambda: m.inventory(changed,pin,rows['forms_left.json']),'for another tree')
    # Synthetic manual review only, in memory, cannot be persisted or confused with a release receipt.
    review.update(reviewer='fixture',reviewed_complete=True,cli_review='fixture',scope_review='fixture')
    for row in review['forms']+review['within_form_controls']:
        row['writer']='fixture'
        if row['id']=='config.audit_extra':
            row.update(category='configuration',purpose='test',syntax='audit_extra',evidence='tests/intent_engine/test_ledger.py')
    assert m.inventory(changed,pin,review)[1]
    bad=deepcopy(review)
    bad['forms'].pop()
    rejected(lambda: m.inventory(changed,pin,bad),'enumerated surface')
    bad=deepcopy(review)
    bad['forms'].append(bad['forms'][0])
    rejected(lambda: m.inventory(changed,pin,bad),'duplicate')
    bad=deepcopy(review)
    bad['within_form_controls'].append(bad['forms'].pop(0))
    rejected(lambda: m.inventory(changed,pin,bad),'recategorized')
    bad=deepcopy(review)
    bad['forms']=[row for row in bad['forms'] if row['id']!='ledger.listed']
    rejected(lambda: m.inventory(changed,pin,bad),'retirements')
    print('OK new configuration key, unreviewed inventory, stale pin, missing, duplicate, reclassified and retired entries.')

if __name__=='__main__':
    if not __debug__: raise RuntimeError('assertions required')
    pin=m.Tree(m.HERE.parents[1]/'FlowGuard',m.PIN)
    test_reference(pin)
    test_blocks(pin)
    test_cli(pin)
    test_forms(pin)
