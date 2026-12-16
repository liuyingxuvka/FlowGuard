"""Same-session recovery vs coverage of adjacent steps, without changes to the product."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
sys.path.insert(0,sys.argv[1])
from tests.intent_engine import test_flow_model as t
from flowguard.intent.flow import Capture, Node, Flow, check_flow

SAMPLE="""
class App:
    def __init__(self):
        self.held=False
    # flowguard: event COLD()
    def cold(self): pass
    # flowguard: event FAILED()
    def failed(self):
        self.held=True
        return False
    # flowguard: event READY()
    def ready(self): pass
    # flowguard: event NEW()
    def new(self):
        return not self.held
    # flowguard: event QUIT()
    def quit(self): pass
"""
with TemporaryDirectory() as d:
    idx,m=t.source(Path(d),SAMPLE)
    nodes=[Node(k,k.upper(),phase='return',start=k in {'cold','failed'},end=k in {'new','quit'})
           for k in ('cold','failed','ready','new','quit')]
    graph=Flow('ROUTES','assumed: entry and exit',nodes,
               [('cold','ready'),('failed','ready'),('ready','new'),('ready','quit')])
    def run(first,last):
        app=m.App()
        with Capture(Path(d),idx,first+'_'+last) as act:
            getattr(app,first)()
            app.ready()
            val=getattr(app,last)()
        return act.events,val
    one,a=run('failed','quit')
    two,b=run('cold','new')
    third,c=run('failed','new')
    assert a is None and b is True and c is False
    for events in (one,one+two,one+two+third):
        res=check_flow(graph,idx,events)
        print(res['verdict'],res['runtime']['cases'],res['runtime']['observed_edges'],res['grey'])
    print('new after cold',b,'new after failure',c)
    must=Flow('RECOVERY','assumed: mandatory specific route',(nodes[1],nodes[2],nodes[3]),
              [('failed','ready'),('ready','new')])
    empty=check_flow(must,idx,[])
    seen=check_flow(must,idx,third)
    print('specified only: untested then tested without outcome',empty['verdict'],seen['verdict'])

    from flowguard.intent.flow import _group_cases, _matching_nodes
    def gaps(events):
        bycase,ignored,grey,_=_group_cases(graph,events,idx)
        assert not grey and not ignored
        adjacent=set()
        traversed=set()
        for observations in bycase.values():
            route=[]
            for event in observations:
                matches=_matching_nodes(graph,event,observations,idx)
                assert len(matches)<=1
                route.extend(x.name for x in matches)
            adjacent.update(zip(route,route[1:]))
            traversed.update(zip(route,route[1:],route[2:]))
        return {(a,b,z) for a,b in adjacent for y,z in adjacent if b==y}-traversed
    fourth,_=run('cold','quit')
    for data,count in [(one+two,2),(one+two+fourth,1),(one+two+third+fourth,0)]:
        assert check_flow(graph,idx,data)['verdict']=='ok'
        missing=sorted(gaps(data))
        assert len(missing)==count
        print('unseen sequence',len(missing),missing)
    # A parallel valid domain permits only the two original pairs.
    allowed={('failed','ready','quit'),('cold','ready','new')}
    assert gaps(one+two).isdisjoint(allowed)
    print('if continuation depends on origin: invalid proposals',len(gaps(one+two)-allowed))
    for n in (2,5,10):
        print('unique arrivals and departures',n,'observed pairs',n,'extra untested pairs',n*n-n)

