"""Recheck an existing synthetic link against the 411 real observations in the independent preview checkout."""
from pathlib import Path as P
from types import SimpleNamespace
from flowguard.intent import cache
from collections import Counter
from runpy import run_path
hint_for_link = run_path(str(P(__file__).with_name("scope-signal.py")))["hint_for_link"]
cfg=SimpleNamespace(root=P.cwd(),cache=P.cwd()/'.flowguard/cache')
r=cache.read_runs(cfg)[0]
t=cache.saved_pytest_tests(r)
assert t and t['selection_known'] and not t['collection_errors']
rule='rule.demo'
control={**r,'lines':[{'rule_site':True,'name':rule}]}
seen=[node for node,item in t['items'].items() if item['selected'] and item.get('phases',{}).get('call')=='passed']
assert len(t['items'])==len(seen)==411
groups={node.partition('[')[0] for node in seen if '[' in node}
assert sum('['in n for n in seen)==232 and len(groups)==len(groups-set(t['items']))==44
assert all(hint_for_link(control,t,rule,node)=='ran' for node in seen)
assert all(hint_for_link(control,t,rule,node)=='check-cases' for node in groups)
assert all(hint_for_link(r,t,rule,node)=='unrelated' for node in seen)
q=seen[0]
for name,work,expected in [
 ('interruption',{**control,'started':1},'unknown'),
 ('not-pytest',{**control,'run':'check'},'unknown')]:
 assert hint_for_link(work,t,rule,q)==expected
for update,expected in [
 ({'selection_known':False},'unknown'),
 ({'collection_errors':['case']},'unknown'),
 ({'items':{q:{'selected':True,'phases':{'setup':'skipped'}}}},'unknown'),
 ({'items':{q:{'selected':True,'phases':{'call':'xfailed'}}}},'unknown'),
 ({'items':{q:{'selected':True,'phases':{'setup':'passed','call':'failed'}}}},'test-failed'),
 ({'items':{q:{'selected':False,'phases':{}}}},'no-receipt'),
 ({'items':{q:{'selected':True,'selected_count':2,'reported_count':1,'phases':{'call':'passed'}}}},'unknown'),
 ({'items':{q+'other':{'selected':True,'phases':{'call':'passed'}}}},'no-receipt')]:
 assert hint_for_link(control,{**t,**update},rule,q)==expected
print('selection checks: 411 actual records including 232 parameter choices in 44 families, 10 synthetic controls')
