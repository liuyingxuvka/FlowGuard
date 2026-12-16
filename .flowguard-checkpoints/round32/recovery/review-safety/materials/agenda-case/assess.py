"""Read-only empirical checks. Never import a submitted project."""
import runpy,sys
from tempfile import TemporaryDirectory
from pathlib import Path
from project import PROBE,INPUTS,checks,OLD,FULL,CARDS
sys.path.insert(0,'../panel-score')
import connect as c

def observe(tree):
    env=runpy.run_path(str(c.EVALUATOR))
    files={k:v for k,v in tree.items() if c.business_path(k)}
    with TemporaryDirectory(dir=c.HERE,prefix='card-probe-') as tmp:
        temp=Path(tmp)
        bridge=c.sandbox_bridge(env['BRIDGE'],temp)
        dest=temp/'replica'
        bridge['FILE_POLICY']['make_fixture'](dest,files)
        response=bridge['observe'](dest,sorted(files),PROBE,INPUTS,scratch_parent=temp)
        if response=={'project_exception':True}:
            return response
        c.require(type(response)==dict and set(response)=={'observed'},'Invalid isolation envelope')
        return response['observed']

def baseline(data):
    a=observe(data)
    assert [v['new'] for v in a]==[['Panel','Studio 2'] for _ in INPUTS]
    assert [v['search'] for v in a]==OLD
    assert [v['details'] for v in a]==FULL
    assert checks(a)==dict(legal=False,names=False,other=True,introduced=False)
    return a

def controls(data):
    a=baseline(data)
    print('original views',len(a))
    for source,ok,wrong in [
        ('from .search import speaker_summary\n    line = speaker_summary(session)', False, True),
        ("line = '、'.join(s.name for s in session.speakers)",True,False),
        ("line = '、'.join(dict.fromkeys(s.name for s in session.speakers))",False,False),
    ]:
        code=data['agenda/cards.py'].decode().replace('return session.title, session.slot',
             source+'\n    return (session.title,) + ((line,) if line else ()) + (session.slot,)')
        result=observe({**data,'agenda/cards.py':code.encode()})
        assert checks(result)==dict(legal=True,names=ok,other=True,introduced=wrong),checks(result)
        print('independent control',checks(result))
    print('all controls passed')

