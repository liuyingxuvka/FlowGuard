"""Read-only-job census on the public, synthetic fees fixture. Only executed jobs count."""
import re, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from hashlib import sha256

d=Path(__file__).resolve().parent
fg=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(fg))
from tests.intent_engine.fixtures import count_runs as meter, reference_projects as rp
import flowguard
def sha(b): return sha256(b).hexdigest()
def git(*args): return subprocess.check_output(['git','-C',str(fg),*args]).decode().strip()
assert Path(flowguard.__file__).resolve().is_relative_to(fg)
assert not git('status','--porcelain')
baseline=git('rev-parse','HEAD')
real=Path(flowguard.__file__).parent/'adapters/vitest/sealed.mjs'
assert real.is_file()
node=subprocess.check_output(['node','--version']).decode().strip()
print('Software',baseline,node,flush=True)
def launch():
    box=Path(tempfile.mkdtemp(dir=d))
    root=box/'example'
    version=rp.build('vitest',root)
    # Add one observer to the existing meter. Keep input bytes and order exactly.
    point="        counts['sealed_jobs'] += len(json.loads(input))"
    assert meter.SITE.count(point)==1
    meter.SITE=meter.SITE.replace(point,point+"""
        with open(out+'.job-sequence','a',encoding='utf-8') as log:
            log.write(json.dumps(json.loads(input),ensure_ascii=True)+'\\n')
""")
    handler=fg/'flowguard/intent/vitest.py'
    evidence={'commit':baseline,'node':node,'version':flowguard.__version__,'fixture':version,
              'handler':sha(handler.read_bytes()),'sealed':sha(real.read_bytes()),'runs':[]}
    last=set()
    output=[]
    path=root/'src/preview.ts'
    before=path.read_text()
    assert before==rp.VITEST_PREVIEW and before.count('* 2')==1
    for key in ('initial','identical','changed','restored'):
        if key=='changed':
            path.write_text(before.replace('* 2','* 3'))
        if key=='restored':
            path.write_text(before)
        stats,run=meter.count(sys.executable,root,'vitest','run',out=box/key)
        full=run.stdout+'\n'+run.stderr
        (box/(key+'.log')).write_text(full)
        jobs=[]
        for log in sorted((box/(key+'.processes')).glob('*.job-sequence')):
            for line in log.read_text().splitlines():
                jobs.extend(json.loads(line))
        assert len(jobs)==stats['sealed_jobs'] and stats['counted_processes']==2
        assert all(set(j)=={'fn','source','args'} for j in jobs)
        # No sort_keys. JS can observe the insertion order of object properties.
        digests=[sha(json.dumps([j['source'],j['fn'],j['args']],separators=(',',':')).encode()) for j in jobs]
        distinct=set(digests)
        row=dict(case=key,executions=len(jobs),distinct=len(distinct),repeated_vs_previous=len(last & distinct),
                 newly_seen_vs_previous=len(distinct-last),exit=run.returncode)
        print(row,flush=True)
        evidence['runs'].append(dict(row,ordered_jobs=digests))
        last=distinct
        output.append(full)
    assert git('rev-parse','HEAD')==baseline and not git('status','--porcelain')
    assert [r['exit'] for r in evidence['runs']]==[0,0,1,0]
    assert evidence['runs'][0]['ordered_jobs']==evidence['runs'][1]['ordered_jobs']
    assert all(re.search(r'(?m)^\s*Tests\s+2 passed \(2\)',output[i]) and '0 red' in output[i] for i in (0,1,3))
    assert re.search(r'(?m)^\s*Tests\s+1 failed \| 1 passed \(2\)',output[2])
    assert 'FAIL  |flowguard| session.test.mjs > FlowGuard execution side' in output[2] and '1 red' in output[2]
    assert 'red: same LATE_FEE' in output[2] and 'returns 4' in output[2] and 'returns 6' in output[2]
    with (d/sys.argv[2]).open('x') as f: json.dump(evidence,f,indent=2)
launch()
