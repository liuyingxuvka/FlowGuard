"""Reproduce the independent display review with generated inputs only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json,sqlite3,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_query as v
import view_detail as extra

def must_reject(op,*args):
    try:op(*args)
    except AssertionError:return
    raise AssertionError('accepted changed evidence')

line=dict(kind='not compared',name='same:tax',text='taxes',detail=['flowguard:not-compared:review','tests: check again'],function='mod',places=[],step='')
legacy=dict(kind='before',name='standing backlog',function='',places=[],step='inspect',
            detail=[json.dumps([[],{'total':12,'substitute':4}])])
r=dict(lines=[line,legacy],function_tests=dict(mod=['unit_a']),compared=['sample'],tests_line='tests: truncated',ignored=3)
body=['tests: truncated','not compared: taxes','    tests: check again','    at a.py:19 example',
      '    finding same:tax','    ran in 1 test: unit_a; FlowGuard did not read its assertions',
      'before: standing backlog: 12 unreviewed legacy fallbacks (4 substitute return) -> inspect',
      'ignored: 3 (act = "ignore")','compared, unchanged:','    sample']
with TemporaryDirectory() as t:
    root=Path(t)
    d=root/'.flowguard/cache'
    d.mkdir(parents=True)
    con=sqlite3.connect(d/'map.sqlite')
    con.execute('create table node (id,file,line,qual)')
    con.execute("insert into node values ('mod','a.py',19,'example')")
    con.commit()
    con.close()
    mapping=v.inferred(root,r['lines'])
    assert mapping=={'mod':'a.py:19 example'}
    v.inspect_body(r,body,mapping)
    for i in range(len(body)):
        must_reject(v.inspect_body,r,body[:i]+body[i+1:],mapping)
        other=body[:];other[i]=other[i]+' false'
        if i==6:other[i]=body[i].replace('12','999')
        must_reject(v.inspect_body,r,other,mapping)
    for i in (4,5,6,7,10):
        must_reject(v.inspect_body,r,body[:i]+['    at b.py:2 unexpected']+body[i:],mapping)
    for kind in ('loosened','red','changed'):
        must_reject(extra.visible_flags,['FlowGuard'],{'lines':[dict(kind=kind)]})
    must_reject(extra.same_heading,'FlowGuard 8 last run: check at x',dict(stamp=1,version='8',run='check'))
    for role in ['reference','candidate']:
        f=root/role
        f.mkdir()
        (f/'check.status').write_text('0')
        note=dict(title='FlowGuard 7.0 (since aaaaaaa): 0 red',run='check',scope='repo',extra={},**r)
        (f/'check.observed').write_text(json.dumps(note))
        original=note['title']+'\nbefore: a\nknown: b\n'
        (f/'check.out').write_text(original)
    assert v.compare(root,'check')['identical']
    for new in ['red: x\nchanged: y\nloosened: z\n'+original, original.replace('before: a\nknown: b','known: b\nbefore: a')]:
        (f/'check.out').write_text(new)
        result=v.compare(root,'check')
        assert not result['identical'] and not result['daily_order']
        if new.startswith('red:'):
            assert result['daily_sizes']==[3,6] and result['critical_daily_delta']==(0,3)
    for key,value in [('title',note['title'].replace('a'*7,'c'*7)),('title',note['title'].replace('0 red','1 red')),
                       ('extra',{'function_tests':{'mod':['other']}})]:
        m=note|{key:value}
        (f/'check.observed').write_text(json.dumps(m))
        (f/'check.out').write_text(original.replace(note['title'],m['title']))
        assert not v.compare(root,'check')['identical']
    print('Synthetic display: missing and altered content, extra locations, missing flags, wrong stamp, lines before title, order, heading and coverage changes rejected.')
