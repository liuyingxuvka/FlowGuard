"""Declaring a legitimate attempt and an illegal result separately in an isolated example."""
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
        self.on_disk='original'
    # flowguard: event LOAD()
    def try_load(self) -> bool:
        return False
    # flowguard: event WRITE()
    def overwrite(self) -> bool:
        if self.variant!='reject':
            self.on_disk='changed'
        return self.variant=='allow'
    # flowguard: event STORE()
    def read_back(self) -> str:
        return self.on_disk
"""
with TemporaryDirectory() as d:
    idx,m=t.source(Path(d),SAMPLE)
    def guarded(loaded,accepted,contents):
        return not loaded and not accepted and contents=='original'
    rule=t.relation(guarded,dict(loaded=bool,accepted=bool,contents=str),'REJECT_AND_KEEP')
    nodes=tuple(Node(n,n.upper(),phase='return') for n in ['load','write','store'])
    edges=(('load','write'),('write','store'))
    rel=Relation(rule,{'loaded':Read('load'),'accepted':Read('write'),'contents':Read('store')},on='store')
    for variant in ('reject','allow','false_reject'):
        app=m.Session(variant)
        with Capture(Path(d),idx,variant) as c:
            result=app.try_load(),app.overwrite(),app.read_back()
        observed=[runtime_check(Flow('NEGATIVE','assumed: simulated',nodes,edges,relations),c.events,idx)['verdict'] for relations in ((),(rel,))]
        print(variant,result,observed)
        assert observed==['ok','ok' if variant=='reject' else 'red']
        assert (result==(False,False,'original'))==(variant=='reject')

