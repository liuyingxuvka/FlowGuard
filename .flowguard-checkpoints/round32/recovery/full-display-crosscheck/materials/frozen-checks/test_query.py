from datetime import datetime
stamp=datetime.fromtimestamp(1).strftime("%Y-%m-%d %H:%M:%S")
"""Fresh output and full query must agree even if both processes exit successfully."""
import json,sqlite3,sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_query import saved, verify, compare
def expect_bad(op):
    try:op()
    except (AssertionError,IndexError):return
    raise AssertionError('bad evidence accepted')
with TemporaryDirectory() as td:
    group=Path(td)
    for side in ('reference','candidate'):
        f=group/side
        root=f/'project'
        cache=root/'.flowguard/cache'
        cache.mkdir(parents=True)
        assert saved(root,'check') is None
        db=sqlite3.connect(cache/'task.sqlite')
        db.execute('create table meta(k primary key,v)')
        assert saved(root,'check') is None
        record=dict(stamp=1,run='check',scope='repo',version='8',title='T',lines=[
                dict(kind='not compared',name='site',function='f',text='why',places=[],detail=[],step='')],ignored=0,compared=[])
        def save(**items):
            db.execute("INSERT OR REPLACE INTO meta values('last_lines',?)",(json.dumps(record|items),))
            db.commit()
        (f/'check.status').write_text('0')
        (f/'check.out').write_text('T\n')
        def show(text): (f/'check-full.out').write_text('FlowGuard 8 last run: check at '+stamp+'\n'+text+'\n')
        def check():verify(f,root,'check',saved(root,'check'))
        save()
        show('old')
        expect_bad(check)
        show('T')
        expect_bad(check)
        show('T\nnot compared: why')
        for change in [dict(run='pytest'),dict(stamp=None),dict(started=3),dict(scope='partial'),
                       dict(lines=[dict(kind='red',name='f')])]:
            save(**change)
            expect_bad(check)
        save()
        check()
        db.close()
    assert compare(group,'check')['identical']
    for name,src in [('check.observed','why'),('check.observed','site'),('check.out','T'),('check.status','0')]:
        p=f/name
        orig=p.read_text()
        p.write_text(orig.replace(src,{'0':'1','T':'T\nred: danger'}.get(src,'changed')))
        assert not compare(group,'check')['identical']
        p.write_text(orig)
    print('Two fresh reports paired, stale or wrong evidence and four altered outcomes rejected.')

