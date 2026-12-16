from datetime import datetime
stamp=datetime.fromtimestamp(1).strftime("%Y-%m-%d %H:%M:%S")
"""Display and per-run receipts have to agree even when commands succeed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3, sys, json
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_query import verify,saved,compare
def bad(fn):
    try: fn()
    except (AssertionError,IndexError):return
    raise AssertionError('expected a discrepancy')
with TemporaryDirectory() as td:
    root=Path(td)
    for arm in ('reference','candidate'):
        f=root/arm
        p=f/'project'
        c=p/'.flowguard/cache'
        c.mkdir(parents=True)
        assert saved(p,'check') is None
        db=sqlite3.connect(c/'task.sqlite')
        db.execute('CREATE TABLE meta(k PRIMARY KEY,v)')
        assert saved(p,'check') is None
        def save(**changes):
            db.execute("REPLACE INTO meta VALUES ('last_lines',?)",(json.dumps(record|changes),))
            db.commit()
        def show(text): (f/'check-full.out').write_text('FlowGuard 8 last run: check at '+stamp+'\n'+text+'\n')
        def probe(): verify(f,p,'check',before)
        item=dict(kind='not compared',name='same:rate',function='f',text='rate',detail=['flowguard:not-compared:scope','no calls'],step='inspect',places=['m.py:f'])
        stock=dict(kind='before',name='standing backlog',text='standing backlog',function='',detail=[json.dumps([[['labels:k','label']],{}])],step='review',places=[])
        record=dict(stamp=1,run='check',scope='repo',version='8',title='T',lines=[item,item,stock],ignored=0,compared=[])
        save()
        before=saved(p,'check')
        (f/'check.status').write_text('0')
        (f/'check.out').write_text('T\n')
        unit='not compared: rate -> inspect\n    no calls\n    at m.py:f\n    finding same:rate\n'
        full='T\n'+unit*2+'before: standing backlog: 1 open structure issue -> review\n    labels:k: label'
        for fake in ['old','T','T\n'+unit,full.replace(unit,''),full.replace(unit,'',1),full.replace(unit,unit*2,1),
                     full.replace('m.py:f','m.py:g',1),full.replace('no calls','new',1),
                     full.replace('inspect','x',1),full.replace('same:rate','same:x',1),
                     full.replace('labels:k: label','labels:other: label'),
                     full.replace('label','labl',1),full.replace('not compared: rate','changed: rate',1),
                     full.replace('no calls','',1)+'\nFlowGuard 8 last run: other at x\n'+unit]:
            show(fake)
            bad(probe)
        show(full)
        for change in [dict(run='pytest'),dict(stamp=None),dict(stamp=9),dict(started=3),dict(scope='partial'),
                       dict(lines=[dict(item,kind='red')])]:
            save(**change)
            bad(probe)
        save()
        probe()
        db.close()
    assert compare(root,'check')['identical']
    for name,src in [('check.observed','no calls'),('check.observed','same:rate'),('check.out','T'),('check.status','0')]:
        a=f/name
        orig=a.read_text()
        for repl in ({'T':['T\nred: danger','T\nbefore: note','T\nloosened: x','T\nchanged: y','T\nrecorded: rule'], '0':['1']}.get(src,['changed'])):
            a.write_text(orig.replace(src,repl))
            assert not compare(root,'check')['identical']
        a.write_text(orig)
    print('2 valid reports; 14 display changes and 6 record changes rejected per arm; 8 altered pairs rejected.')
