"""Independent count on the two *actual* 7.0.0 checkouts, including no eligible probes.

Does not produce a positive mutation receipt. d3-exact.py still refuses to certify
such a receipt. Compare the full extra unverified records against the source and
the independent ordinary-input controls instead. No changes to either checkout.
"""
from pathlib import Path
from hashlib import sha256
from collections import Counter
import runpy,sys,json,copy
w=Path(__file__).resolve().parent
d,proof=map(Path,sys.argv[1:3])
m=runpy.run_path(str(w/'d3-exact.py'))
o=m['load_arm'](d/'ordinary',0,False)
root=d/'deep'
m['verify_checkout'](root)
try:
    m['load_arm'](root,0,True)
except ValueError as error:
    assert str(error).endswith(': no recorded mutations')
else:
    raise AssertionError('The positive-mutation check must not pass here.')
for arm in ('ordinary','deep'):
    assert (d/(arm+'.exit')).read_text().strip()=='0'
    lines=(d/(arm+'.receipt')).read_text().splitlines()
    assert 'child_exit=0' in lines and 'fully_drained=True' in lines
cache=root/'.flowguard/cache'
meta,res,rd=m['read_receipts'](cache/'task.sqlite')
a=meta['intent_attempt']
assert a==meta['intent_collection'] and a['deep'] is True
assert a['sentinel']=='ok' and not (a['errors'] or a['missing'] or a['deferred'] or a['exit'])
assert a['declared']==a['collected']==a['selected']==len(res)==37
complete=a['complete_collection']
assert complete['collected_nodeids']==complete['completed_nodeids']
native=m['read_native'](cache/'check-output.txt',complete['collected_nodeids'],rd)
assert native==o['native'] and [list(r) for r in rd]==o['readings']
assert Counter(native.values())==dict(PASSED=3721,SKIPPED=2)
controls=[name for name,status in native.items() if '/test_deep_mode.py::' in name and status=='PASSED']
assert len(controls)==5
last=meta['last_lines']
assert last['scope']=='repo' and last['run']=='check' and last['version']=='7.0.0'
assert len(last['baseline'])>=7 and m['PIN'].startswith(last['baseline'])
assert not last.get('ignored_entries') and not o['ignored_entries']
assert last['compared']==o['compared']
expected={n.replace(':cells]',':live]') for n in o['results'] if n.endswith(':cells]')}
live={n:r for n,r in res.items() if r['payload']['kind']=='live'}
assert set(live)==expected and len(live)==8
assert set(o['results'])==res.keys()-live.keys() and len(o['results'])==29
assert set(a['unverified'])==set(o['attempt']['unverified'])|expected
assert len(a['unverified'])==32 and len(o['attempt']['unverified'])==24
extras=[l for l in last['lines'] if l not in o['lines']]
assert len(extras)==8 and len(o['lines'])==28
assert [l for l in last['lines'] if l not in extras]==o['lines']
assert {l['name'] for l in extras}=={'not compared:'+n.split('::')[1] for n in expected}
assert all(l['kind']=='not compared' for l in extras)
removed={'flowguard.structure.paths:'+n for n in ('_accepted','_lexical','_environment','_resolved')}
diffs={}
for n,before in o['results'].items():
    after=m['canonical'](res[n],root)
    after['payload'].pop('seconds',None)
    if after==before: continue
    assert '::PROJECT_CODE[' in n
    orig=copy.deepcopy(before)
    left=orig['payload']
    right=after['payload']
    if n.endswith('[rules]'):
        left,right=left['own_contract'],right['own_contract']
    else:
        assert n.endswith(':cells]')
    assert len(left['footprint'])==5 and len(right['footprint'])==1
    assert set(left['footprint'])==set(right['footprint'])|removed
    diffs[n]=dict(old=left['footprint'],new=right['footprint'])
    left['footprint']=right['footprint']
    assert orig==after
assert len(diffs)==2
surface=[]
actual=set()
for name,item in live.items():
    p=item['payload']
    assert item['verdict']=='grey' and p['verdict']=='grey'
    assert not p['red'] and not p.get('before') and not p.get('contract_failure')
    assert p['mutants']==p['k']==p['n']==0
    assert len(p['info'])==1 and 'liveness has nothing to require' in p['info'][0]
    assert p['grey'][0]=='nothing to require: 0 realized decision sites -> bind the real decision or declare why equivalent'
    for site in p['sites']:
        assert site['realized'] is False and not site['mutants'] and site['live'] is None
    for note in p['grey'][1:]:
        assert note.startswith('unreached site ') and ' -> add a reaching row or equivalent reason' in note
        actual.add(note.removeprefix('unreached site ').split(' -> ')[0])
    surface.append(dict(name=name,count=len(p['sites']),diagnostics=p['grey'],info=p['info']))
assert sum(item['count'] for item in surface)==85
assert sum(len(item['diagnostics'])-1 for item in surface)==len(actual)==5
f=json.loads(proof.read_bytes())
assert f['commit']==m['PIN'] and f['version']=='7.0.0'
for file,hash_value in f['source_sha256'].items():
    assert sha256((root/file).read_bytes()).hexdigest()==hash_value
checks={}
for sample in f['site_measurements']:
    file=sample['target'].split(':')[0].replace('.','/')+'.py'
    label=f"{file}:{sample['line']} {sample['source']}"
    assert label in actual and label not in checks
    assert {v for vs in sample['reached_by'].values() for v in vs}=={True,False}
    delta=sample['ordinary_inputs_that_change_answer']
    assert delta and all(k in f['ordinary_expected_controls'] for k in delta)
    checks[label]=delta
assert set(checks)==actual
evidence=dict(commit=m['PIN'],exit=[0,0],ordinary_tests=Counter(native.values()),inner_controls=controls,
              intent=[29,37],unverified=[24,32],common_report_rows=len(o['lines']),only_new_rows=8,
              common_state_differences=diffs,deep_only=surface,raw_sites=85,realized_sites=0,
              positive_mutation_receipt=False,mutations=0,independent_flips=checks,
              observed_deep_only_actionable_findings=0,
              scope='Public source on this pin only. No statement about coverage, absence of defects or results on other projects.')
(d/'census.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
print('Compared all 3723 native statuses, 29 common items and all 8 extra items. No eligible mutations. All 5 unobserved conditions independently exercised.')
