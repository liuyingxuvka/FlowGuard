"""Exercise public Git trailers on fabricated identifiers with no archive writes."""
from pathlib import Path
import sys,subprocess,tempfile
from flowguard.map import requests
assert __debug__ and Path(requests.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
with tempfile.TemporaryDirectory() as d:
    root=Path(d)
    def git(*args):
        return subprocess.check_output(['git',*args],cwd=root).decode().strip()
    git('init','-q','-b','main')
    git('commit','--allow-empty','-qm','Reference declaration','-m','Request: R1, R2 R3')
    first=git('rev-parse','HEAD')
    git('commit','--allow-empty','-qm','Invalid control','-m','Request: not.valid')
    refs,known=requests.request_citations(root)
    assert known and refs=={k:['commit '+first[:7]] for k in ('R1','R2','R3')}
    assert any('malformed Request:' in x for x in requests.request_commits(root)['unknown'])
    assert not (root/'.flowguard').exists()
    git('commit','--allow-empty','-qm','Valid identifier outside numeric convention','-m','Request: wrong')
    assert requests.request_citations(root)[0]['wrong']==['commit '+git('rev-parse','HEAD')[:7]]
    print('Referenced three identifiers, rejected malformed line, no project records written.')

