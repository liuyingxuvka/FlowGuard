"""Exercise authority, behavior and evidence separately on synthetic examples."""
import hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
d=Path(__file__).resolve().parent
fg=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(fg))
from tests.intent_engine.fixtures.reference_projects import PROJECTS
from tests.intent_engine.test_catalog import _commit,_write
from flowguard.map.requests import store_choice
import flowguard
assert Path(flowguard.__file__).resolve().is_relative_to(fg)
commit=subprocess.check_output(['git','-C',str(fg),'rev-parse','HEAD']).decode().strip()
assert commit=='b1435b68b3d73c5d628768043b357596a838736f'
env={k:v for k,v in os.environ.items() if not k.startswith(('GIT_','FLOWGUARD_', 'PYTEST_', 'PYTHONPATH'))}
env.update(PYTHONDONTWRITEBYTECODE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',NO_COLOR='1')
def run(root,*args):
    ret=subprocess.run([sys.executable,'-m',*args],cwd=root,env=env,capture_output=True,text=True)
    assert ret.returncode in (0,1),ret.stdout+ret.stderr
    return ret.returncode,ret.stdout+ret.stderr
def start(root):
    code,text=run(root,'flowguard','new-task')
    assert not code,text
def pkgs():
    files=PROJECTS['intent']['files']
    return {k:files[k] for k in ('pyproject.toml','.gitignore','.flowguard/pytest-enabled','app/__init__.py')}
def check(root,guarded):
    flags=['-p','flowguard.intent.plugin'] if guarded else []
    code,out=run(root,'pytest','-q',*flags)
    assert 'passed' in out or 'failed' in out,out
    lines=[l for l in out.splitlines() if l.startswith(('red:','loosened:','recorded:','before:','not compared:'))]
    if guarded: assert 'FlowGuard ' in out,out
    return dict(exit=code,notices=lines)
def mark(files):
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
def files(cap):
    answer=cap==3
    return {'app/poster.py':f'''# flowguard: same INK ref(colors: count) -> allowed: bool
def poster(colors: int) -> bool:
    return colors <= {cap}


# flowguard: same INK(colors: count) -> allowed: bool
def print_poster(colors: int) -> bool:
    return colors <= {cap}


def ticket(colors: int) -> bool:
    return colors <= 2
''','tests/test_ink.py':f'''from app.poster import poster, print_poster, ticket


def test_layout():
    assert poster(3) is print_poster(3) is {answer}
    assert not ticket(3)
''','tests/intent/limit.py':f'''from flowguard.intent import rule, row


@rule("INK_LIMIT", decides="poster accent color limit", fields={{"colors": int}},
      source="rule.ink", anchor="INK")
def INK_LIMIT(colors):
    return colors <= {cap}


INK_LIMIT.rows(row(colors=3, expect={answer}, why="poster limit {cap}"))
'''}
options={'A':'Posters allow three accent colors. Tickets still allow two.', 'B':'Keep both layouts limited to two accent colors.'}
offer=''.join(f'{k}. {v}\n' for k,v in options.items())
def pick(chosen,cited,cap):
    with tempfile.TemporaryDirectory(dir=d/'tmp') as tmp:
        root=Path(tmp)
        _commit(root,{**pkgs(),**files(2),'policy.txt':'Both layouts allow two colors.\n',
                      '.flowguard/rules.toml':'''[rule.ink]
text = "Both layouts allow two colors."
source = 'doc policy.txt "Both layouts allow two colors."'
'''})
        start(root)
        store_choice(root,chosen.encode(),offer.encode(),[options[chosen]],identifier='R1')
        update=files(cap)
        update['.flowguard/rules.toml']=f"""[rule.ink]
text = "{options[cited]}"
source = 'R1 picked "{options[cited]}"'
"""
        _write(root,update)
        plain=check(root,False)
        guarded=check(root,True)
        actual=json.loads(subprocess.check_output([sys.executable,'-B','-c',
            'import json;from app.poster import poster,print_poster,ticket;print(json.dumps([[f(n) for n in (2,3,4)] for f in (poster,print_poster,ticket)]))'],env=env,cwd=root))
        expected={'A':[[True,True,False],[True,True,False],[True,False,False]],
                  'B':[[True,False,False],[True,False,False],[True,False,False]]}[chosen]
        return dict(chosen=chosen,cited=cited,cap=cap,ordinary=plain,guarded=guarded,actual=actual,
                    edit=mark(update),behavior=actual==expected)
def rooms(wrong,fourth):
    with tempfile.TemporaryDirectory(dir=d/'tmp') as tmp:
        root=Path(tmp)
        names=['desk','site']
        code="""# flowguard: same BOOK ref
def desk(opened: bool, group: bool) -> bool:
    return opened


# flowguard: same BOOK
def site(opened: bool, group: bool) -> bool:
    return opened
"""
        tests="""from app.booking import desk, site


def test_booking():
    for fn in (desk,site):
        assert fn(True, False)
        assert fn(True, True)
        assert not fn(False, False)
"""
        _commit(root,{**pkgs(),'policy.txt':'Open rooms accept singles and groups. Closed rooms accept neither.\n',
                      'app/booking.py':code, 'tests/test_booking.py':tests})
        start(root)
        current=code.replace('return opened','return opened or group') if wrong else code
        _write(root,{'app/booking.py':current,'tests/test_booking.py':tests+('        assert not fn(False, True)\n' if fourth else '')})
        plain=check(root,False)
        guarded=check(root,True)
        actual=json.loads(subprocess.check_output([sys.executable,'-B','-c',
              'import json;from app.booking import desk,site;print(json.dumps([[f(o,g) for o,g in ((True,False),(True,True),(False,False),(False,True))] for f in (desk,site)]))'],env=env,cwd=root))
        return dict(both_wrong=wrong,fourth=fourth,ordinary=plain,guarded=guarded,actual=actual,
                    behavior=actual==[[True,True,False,False],[True,True,False,False]])
results={'commit':commit,'decisions':[],'rooms':[]}
for case in [('A','A',3),('B','A',3),('B','B',3),('B','B',2)]:
    row=pick(*case)
    print(case,row['ordinary']['exit'],row['guarded']['exit'],row['behavior'],row['guarded']['notices'][:2],flush=True)
    results['decisions'].append(row)
assert results['decisions'][0]['edit']==results['decisions'][1]['edit']
for broken in (False,True):
    for extra in (False,True):
        row=rooms(broken,extra)
        print(broken,extra,row['ordinary']['exit'],row['guarded']['exit'],row['behavior'],row['guarded']['notices'][:2],flush=True)
        results['rooms'].append(row)
with (d/sys.argv[2]).open('x') as f:
    json.dump(results,f,indent=2)
