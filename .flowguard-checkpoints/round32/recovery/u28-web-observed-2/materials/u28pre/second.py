"""Offline, second static count using real comment locations. Private path list only goes to compiler stdin."""
from pathlib import Path
import sys,os,json
from collections import Counter
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here))
from census import syntax_matches,check_root,parse,language_for,field,TS,Analyze,UNKNOWN,YES
from flowguard.map.common import is_test_file
root=Path(os.environ['COPY'])
cfg=check_root(root,synthetic=False)
keys=set()
files=[]
for f in sorted(root.rglob('*')):
    if not f.is_file():continue
    rel=str(f.relative_to(root))
    if language_for(rel) not in TS:continue
    assert not f.is_symlink() and f.resolve().is_relative_to(root)
    data=f.read_bytes()
    if b'flowguard' not in data:continue
    source,tree=parse(data,language_for(rel))
    markers,_=syntax_matches(source,tree)
    for line,(_,fn) in markers.items():
        assert fn and not tree.root_node.has_error
        k=(rel,fn.start_byte)
        assert k not in keys
        keys.add(k)
        role='test' if is_test_file(rel) else 'async' if any(t.type=='async' for t in fn.children) else 'sync'
        outcomes=Analyze(source,fn).run() if role=='sync' else set()
        flags='unknown' if UNKNOWN in outcomes else 'witness' if YES & outcomes else 'other'
        files.append(dict(file=rel,body=len(source[:field(fn,'body').start_byte].decode('utf8').encode('utf-16-le'))//2,role=role,prior=flags))
assert Counter(e['role'] for e in files)=={'test':2,'async':3,'sync':47}
assert sum(1 for e in files if e['prior']=='unknown')==30
assert len(keys)==52
print(json.dumps(files))

