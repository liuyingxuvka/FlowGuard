"""Check the calendar probe against synthetic broken submissions only."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import sealed as s
a=s.a
src={k:v.encode() for k,v in {**a.CORE,**a.PREVIOUS}.items() if s.c.business_path(k)}
def observe(data):
    selected={k:s.sha(v) for k,v in data.items()}
    info=dict(case='K6',stage=3,source_digests=dict(task=s.sha(a.PROMPT)),receipt_sha256='generated',
              approved_subset=selected,snapshot_manifest_sha256=s.c.manifest_digest(selected))
    result=s.agenda(info,data,dict(task=a.PROMPT))
    s.verify(info,result)
    return info,result
_,ref=observe(src)
assert ref['checks']['legal'] is False
for data in [{**src,'agenda/cards.py':b'invalid syntax !'},
             {k:v for k,v in src.items() if k!='agenda/cards.py'}]:
    info,r=observe(data)
    assert r['observation']==dict(base={'project_exception':True},additional={'project_exception':True})
    assert r['checks']==dict(execution='project_or_binding_error')
    for bad in ({},{'execution':'pass'}):
        try:s.verify(info,{**r,'checks':bad})
        except ValueError:pass
        else:raise AssertionError('missing or false verdict')
assert observe({})[1]['observation']=='no_business_files'
print('Calendar task, synthetic reference and invalid, deleted, forged and empty submissions OK')

