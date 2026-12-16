"""Narrow experiment, no changes to project sources. Run on isolated copies."""
import importlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from flowguard.intent.anchors import collect_sources
from flowguard.intent.engine import Engine
from flowguard.intent.flow import Capture, Flow, Node
from flowguard.intent.loader import load

def observe(label, decision, first, second):
    with TemporaryDirectory() as scratch:
        root = Path(scratch)
        (root/'SPEC.txt').write_text(decision+'\n', encoding='utf-8')
        (root/'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["SPEC.txt"]\n')
        path = label+'.py'
        (root/path).write_text(f"""# flowguard: event {first.upper()}()
def {first}():
    raise ValueError('rejected')

# flowguard: event {second.upper()}(outcome: bool)
def {second}(outcome: bool):
    return outcome
""")
        m=load(root=root)
        assert not m.errors, m.errors
        sys.path.insert(0,scratch)
        app=importlib.import_module(label)
        index=collect_sources(root,[(path,label)])
        m.anchor_index=index
        def run(case, before, after, outcome=True):
            with Capture(root,index,case) as cap:
                if before:
                    try: getattr(app,first)()
                    except ValueError: pass
                if after:
                    assert getattr(app,second)(outcome) is outcome
            assert not cap.issues,cap.issues
            return cap.events
        cases=dict(separate=run('before',True,False)+run('after',False,True),
                   together=run('both',True,True),bad_result=run('wrong',True,True,False))
        for expected in (True,False):
            model=Flow('ROUTE','doc SPEC.txt "'+decision+'"',
                       (Node(first,first.upper(),phase='raise',start=True,end=True),
                        Node(second,second.upper(),phase='return',start=True,end=True)),
                       ((first,second),) if expected else ())
            m.flows[model.id]=model
            for which,events in cases.items():
                report=Engine(m).run_flow(model,events)
                runtime=report['runtime']
                print(label, expected, which, runtime['verdict'], runtime['grey'][:1], runtime['red'][:1], report['verdict'])
                if expected and which=='separate':
                    assert runtime['verdict']=='grey' and any('unobserved edge '+first+' -> '+second in x for x in runtime['grey'])
                elif not expected and which!='separate':
                    assert runtime['verdict']=='red' and any('is not allowed' in x for x in runtime['red'])
                else:
                    assert runtime['verdict']=='ok',runtime
        sys.path.pop(0)

observe('case_alpha','A rejected import must not disable a fresh start.','reject','create')
observe('case_beta','A declined payment must not be followed by shipment.','decline','dispatch')

