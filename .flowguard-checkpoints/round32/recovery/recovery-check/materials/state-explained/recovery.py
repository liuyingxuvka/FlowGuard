"""Small fictional state transition for explanation, no real project data."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,sys.argv[1])
from tests.intent_engine import test_flow_model as t
from flowguard.intent.flow import Capture, Flow, Node, Relation, Read, runtime_check
SAMPLE="""
class Session:
    def __init__(self,variant):
        self.variant=variant
        self.active=False
        self.data=[]
    # flowguard: event ATTEMPT()
    def try_open(self) -> bool:
        self.active=True
        self.data=['previous']
        if self.variant!='locked':
            self.active=False
        return False
    # flowguard: event CREATED()
    def create(self) -> bool:
        if self.active:
            return False
        if self.variant!='residue':
            self.data=[]
        return True
    # flowguard: event COUNT()
    def item_count(self) -> int:
        return len(self.data)
"""
with TemporaryDirectory() as d:
    index,m=t.source(Path(d),SAMPLE)
    def postcondition(opened,created,count):
        return not opened and created and count == 0
    rule=t.relation(postcondition,dict(opened=bool,created=bool,count=int),'RECOVERY')
    nodes=(Node('attempt','ATTEMPT',phase='return'),Node('create','CREATED',phase='return'),Node('count','COUNT',phase='return'))
    edges=(('attempt','create'),('create','count'))
    rel=Relation(rule,{'opened':Read('attempt'),'created':Read('create'),'count':Read('count')},on='count')
    for variant in ('correct','locked','residue'):
        assert m.Session(variant).try_open() is False
        blank=m.Session(variant)
        assert blank.create() and blank.item_count()==0
        current=m.Session(variant)
        with Capture(Path(d),index,'one') as events:
            actual=(current.try_open(),current.create(),current.item_count())
        verdicts=[]
        for relations in ((),(rel,)):
            flow=Flow('AFTER_ERROR','assumed: synthetic recovery',nodes,edges,relations)
            r=runtime_check(flow,events.events,index)
            verdicts.append(r['verdict'])
            if r['verdict']=='grey': print(r['grey'][:2])
        print(variant,'independent checks: pass',actual,'order, order with result:',verdicts)
        assert verdicts==['ok','ok' if variant=='correct' else 'red']
        assert (actual==(False,True,0))==(variant=='correct')
