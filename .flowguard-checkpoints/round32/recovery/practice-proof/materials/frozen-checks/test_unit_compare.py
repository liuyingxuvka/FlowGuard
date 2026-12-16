from pathlib import Path
from copy import deepcopy
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from unit_compare import compare,examine,match_records

active='Test Files 1 failed | 2 passed (3)\nTests  1 failed | 2 passed (3)\n FAIL first.test.mjs > a\nError: Test timed out'
bare=active.replace('2 passed','1 passed | 1 skipped')
logs=list(map(lambda t:examine(t,1),[bare,active,active]))
assert compare(logs)['same_failed_cases']==1
app=[{'file':'flowguard.static.test.mjs','tests':[['tool','passed',[]]]},
     {'file':'first.test.mjs','tests':[['a','failed',['Error']]]},
     {'file':'second.test.mjs','tests':[['b','passed',[]]]}]
reports=[dict(errors=0,files=deepcopy(app)) for _ in range(3)]
reports[0]['files'][0]['tests'][0]=['tool not installed','skipped',[]]
assert match_records(reports,logs)==2
for key,bad in [(2,['other','passed',[]]),(0,['tool','skipped',[]]),(1,['a','failed',['TypeError']])]:
    data=deepcopy(reports)
    data[2]['files'][key]['tests'][0]=bad
    try:match_records(data,logs)
    except AssertionError:pass
    else:raise AssertionError('A count was mistaken for identity')
print('Same totals but swapped tests, wrong tool status or error type all rejected.')


from unit_compare import SESSION
enabled=deepcopy(reports)
for entry in enabled[1:]:
    entry['files'].append(dict(file=SESSION,status='passed',tests=[['FlowGuard execution side','passed',[]]]))
enhanced=[logs[0]]+[examine(active.replace('2 passed (3)','3 passed (4)'),1)]*2
assert match_records(enabled,enhanced)==2
for key in ('title','status','extra','missing','other'):
    x=deepcopy(enabled)
    mod=x[2]['files'][-1]
    if key=='title':mod['tests'][0][0]='almost'
    if key=='status':mod['tests'][0][1]='failed'
    if key=='extra':mod['tests'].append(['other','passed',[]])
    if key=='missing':x[2]['files'].pop()
    if key=='other':mod['file']='source/session.test.mjs'
    try:match_records(x,enhanced)
    except AssertionError:pass
    else:raise AssertionError('Additional tool-only module was misclassified')
print('Strict adapter identity checks passed.')

# Unrelated ordinary skips must be equal in all comparisons.
extra=deepcopy(reports)
for r in extra:r['files'].append(dict(file='other.test.mjs',tests=[['skipped control','skipped',[]]]))
skips=[examine(bare.replace('1 skipped (3)','2 skipped (4)'),1)]+[examine(active.replace('2 passed (3)','2 passed | 1 skipped (4)'),1)]*2
assert match_records(extra,skips)==3
print('Ordinary skips across all arms preserved.')
