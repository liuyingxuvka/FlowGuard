"""Count normal jobs and preserve eligible rows in the private lab only."""
import json
import os
import sys
from pathlib import Path

def sink(kind, data):
    path = Path(os.environ['FG_BOUNDARY_CAPTURE'])
    assert path.is_dir() and not path.is_symlink()
    assert path.resolve().is_relative_to(Path(os.environ['S']).resolve())
    with (path / (kind + str(os.getpid()))).open('a',encoding='utf-8') as handle:
        handle.write(json.dumps(data,allow_nan=False) + '\n')

def watch(frame, event, result):
    if event != 'return':
        return
    func=frame.f_code.co_name
    if func not in ('closed_rows','compare_copies','_compare','report'):
        return
    file=frame.f_code.co_filename.replace('\\','/')
    if file.endswith('/flowguard/intent/vitest.py') and func=='closed_rows' and result is not None:
        f=frame.f_locals
        groups=[]
        for name, selected in f['shared'].items():
            points=f['groups'][name]
            ids=[p['id'] for p in points]
            legacy = isinstance(f['jobs'],list)
            records=[r if legacy else r['args'] for ident in ids for r in f['actual'].get(ident,())]
            keys=[json.dumps(args,sort_keys=legacy) for args in selected]
            groups.append(dict(name=name, records=records, inputs=selected, num_members=len(ids),
                both=all(not p['skip'] and not p['old_skip'] for p in points),
                have_baseline=all((ident, prior, key) in f['keys'] for ident in ids for prior in (False,True)
                                  for key in keys)))
        sink('web',dict(groups=groups, jobs=len(f['jobs']), sent=result[4]))
    if not file.endswith('/flowguard/intent/plugin.py') or result is None:
        return
    if func=='compare_copies':
        f=frame.f_locals
        sink('group',dict(name=f['name'],records=f['recorded'],inputs=f['inputs'],
                          num_members=len(f['points']),ran=result.ran))
    if func=='_compare':
        f=frame.f_locals
        reached=f['reached']
        called=sum(len(ps)>1 and any(p['target'] in reached for p in ps) for ps in f['groups'].values())
        sink('runs',dict(f['self'].replay_jobs, reached_multiple=called))

