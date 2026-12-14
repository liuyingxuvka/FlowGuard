from pathlib import Path
import sys
from tests.intent_engine.fixtures import count_runs
from tests.intent_engine.test_owner_copies import _project, COPY_TOTAL_TYPESCRIPT, COPY_TOTAL_PYTHON
a = Path(__file__).resolve().parent
py = a.parent / 'weight-run/sample7/venv/bin/python'
roots = {}
for label in ('seven', 'trial'):
    p = a / ('check-reads-'+label)
    root = _project(p, {
        'billing.py': COPY_TOTAL_PYTHON.format(limit=10),
        'export.py': COPY_TOTAL_PYTHON.format(limit=10).replace('def total', 'def csvTotal'),
        'live.ts': COPY_TOTAL_TYPESCRIPT.format(name='invoiceTotal', limit=10),
        'rollup.ts': COPY_TOTAL_TYPESCRIPT.format(name='estimate', limit=10),
    })
    (p / 'billing.py').write_text(COPY_TOTAL_PYTHON.format(limit=12))
    (p / 'live.ts').write_text(COPY_TOTAL_TYPESCRIPT.format(name='invoiceTotal', limit=12))
    roots[label] = root
count_runs.settle()
found = {}
for label, python in [('seven',py),('trial',sys.executable)]:
    for level in ('fresh','again'):
        key=label+'-'+level
        detail, result=count_runs.count(python,roots[label],'flowguard','check','--static',out=a/(key+'.json'))
        (a/(key+'.txt')).write_text(result.stdout+result.stderr)
        assert result.returncode==0 and 'similar code elsewhere' not in result.stdout
        found[key] = (detail['project_reads'],len(detail['files']['project']))
        print(key, *found[key], detail['files']['project'])
for level in ('fresh','again'):
    assert all(t<=b for t,b in zip(found['trial-'+level],found['seven-'+level]))
