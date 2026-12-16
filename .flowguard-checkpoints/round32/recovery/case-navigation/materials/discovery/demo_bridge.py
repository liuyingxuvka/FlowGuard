"""Prepare public demo evidence. No product imports in the collecting process."""
from pathlib import Path
import hashlib, json, os, subprocess, sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from paired import code, fixture, sections, sha

OLD = '1978ef770b86001ab427941ea8888c304fefbe3d'
FILE = 'examples/fee-drift-demo/run_demo.py'
CASES = ('clean_demo', 'dirty_demo')
ROLES = ('reference', 'candidate')
PYTEST = ['-m', 'pytest', '-q', '--color=no']
PLAIN = PYTEST + ['-p', 'no:flowguard.intent.plugin']
INPUTS = ('.gitignore', 'batch/__init__.py', 'batch/fees.py', 'checkout/__init__.py',
          'checkout/fees.py', 'test_fees.py')

def encode(obj):
    return (json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n').encode()

def env(root, python):
    out = {'HOME':str(root), 'TMPDIR':str(root), 'XDG_CONFIG_HOME':str(root), 'XDG_CACHE_HOME':str(root),
           'PATH':str(python.parent)+':/usr/bin:/bin', 'LC_ALL':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1',
           'GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_NOSYSTEM':'1','PYTHONNOUSERSITE':'1',
           'GIT_AUTHOR_DATE':'2000-01-01T00:00:00Z','GIT_COMMITTER_DATE':'2000-01-01T00:00:00Z'}
    return out

def digest(files):
    return sha(encode({name:sha(data) for name,data in sorted(files.items())}))

def files(source):
    import ast
    expr = {node.targets[0].id:node.value for node in ast.parse(source).body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    left, right, tests = (ast.literal_eval(expr[key]).encode() for key in ('CHECKOUT','BATCH_EXPORT','TEST_FEES'))
    drift = expr['DRIFTED_EXPORT']
    assert isinstance(drift, ast.BinOp) and isinstance(drift.op, ast.Add)
    assert isinstance(drift.left, ast.Call) and drift.left.func.attr == 'replace'
    assert drift.left.func.value.id == 'BATCH_EXPORT' and len(drift.left.args)==2 and not drift.left.keywords
    changed = right.replace(*(ast.literal_eval(x).encode() for x in drift.left.args)) + ast.literal_eval(drift.right).encode()
    base = dict(zip(INPUTS,(b'.flowguard/cache/\n__pycache__/\n.pytest_cache/\n',b'',right,b'',left,tests),strict=True))
    return base, {**base, 'batch/fees.py':changed}

def fixtures(source):
    before, after = files(source)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for name, value in before.items():
            path = root/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(value)
        git = lambda *args: code(root, ['git',*args], env(root,Path(sys.executable))).decode().strip()
        git('init', '-q', '-b', 'main')
        git('config','user.name','FlowGuard Demo')
        git('config','user.email','demo' + chr(64) + 'example.invalid')
        git('add','.')
        git('commit','-qm','initial fees')
        commit=git('rev-parse','HEAD')
    return [dict(commit=commit, contents_sha256=digest(data)) for data in (before,after)]

def prepare(data, old):
    if old:
        target=b', "test_fees.py", check=False'
        assert data.count(target)==3 and data.count(b'"2 passed" in baseline.stdout')==1
        data=data.replace(target,b', check=False').replace(b'"2 passed" in baseline.stdout',b'"3 passed" in baseline.stdout')
        assert data.count(b'"-m", "pytest", "-q"')==3
        data=data.replace(b'"-m", "pytest", "-q"',b'"-m", "pytest", "-q", "--color=no"')
    return data

def plan(a,b):
    assert fixture(a)==fixture(b) and len(fixture(a))==4 and files(a)==files(b)
    frozen = [sha(prepare(x,i==0)) for i,x in enumerate((a,b))]
    result={}
    for case, value in zip(CASES,fixtures(a),strict=True):
        result[case]=dict(fixture=value, argv=['python',*PYTEST], extraction='line-span',
            method=('In the public '+case+' section use the unique FlowGuard title containing (since '
                    'through its last finding before the next blank line. Keep the whole heading. '
                    'Use complete discovery and disable color in both arms. Only on the old demo, '
                    'adjust 2 to 3 successful tests in the baseline self-check. Retain its compact view.'),
            allow_no_project_tests=False, prepared_sha256=dict(zip(ROLES,frozen,strict=True)))
    return result

def source(folder, expected):
    assert code(folder,['git','rev-parse','HEAD'],os.environ).decode().strip()==expected
    assert not code(folder,['git','--no-optional-locks','status','--porcelain'],os.environ)
    raw=code(folder,['git','show','HEAD:'+FILE],os.environ)
    assert (folder/FILE).read_bytes()==raw
    return raw

def observe(script):
    import runpy
    captures=[]
    def monitor(event,args):
        if event!='subprocess.Popen' or len(captures)>=3:
            return
        _, argv, cwd, _ = args
        if argv[1:3]!=['-m','pytest']: return
        root=Path(cwd)
        assert root.is_relative_to(Path.cwd()) and root!=Path.cwd()
        assert not any((root/name).is_symlink() for name in INPUTS)
        original=code(root,['git','rev-list','--max-parents=0','HEAD'],os.environ).decode().strip()
        setup=code(root,['git','rev-parse','HEAD'],os.environ).decode().strip()
        captures.append(dict(args=argv[1:], setup=setup, fixture=dict(commit=original,
            contents_sha256=digest({name:(root/name).read_bytes() for name in INPUTS}))))
        Path('observed.json').write_bytes(encode(captures))
    sys.addaudithook(monitor)
    runpy.run_path(str(script), run_name='__main__')

def collect(bundle,run,source_dir,python,script,role,planned,version):
    local=run/role
    local.mkdir(mode=0o700)
    dest=bundle/'demo'/role
    dest.mkdir(parents=True)
    def artifact(name,data):
        (dest/name).write_bytes(data)
        return dict(path=(dest/name).relative_to(bundle).as_posix(),sha256=sha(data))
    scope=env(local,python)
    probe='import flowguard;print(flowguard.__file__);print(flowguard.__version__)'
    origin, number=code(local,[python,'-I','-B','-c',probe],scope).decode().splitlines()
    assert Path(origin).resolve().is_relative_to(source_dir.resolve()) and number==version
    actual=prepare(script,role=='reference')
    assert all(sha(actual)==p['prepared_sha256'][role] for p in planned.values())
    path=local/'scenario.py'
    path.write_bytes(actual)
    result=subprocess.run([python,'-I','-B',Path(__file__).resolve(),'observe',path],cwd=local,env=scope,capture_output=True)
    stdout=artifact('stdout',result.stdout)
    artifact('stderr',result.stderr)
    artifact('scenario.py',actual)
    assert result.returncode==0,(role,result.returncode)
    real=(local/'observed.json').read_bytes()
    artifact('observed.json',real)
    rows=json.loads(real)
    assert [r['args'] for r in rows]==[PYTEST,PLAIN,PYTEST]
    assert [r['fixture'] for r in rows]==[planned[k]['fixture'] for k in ('clean_demo','dirty_demo','dirty_demo')]
    assert len({r['setup'] for r in rows})==1
    readings=sections(result.stdout,True)
    out={}
    for name in CASES:
        row=readings[name]
        data=result.stdout[slice(*row['span'])]
        assert sha(data)==row['sha256'] and b'partial run' not in data
        assert not data.splitlines()[-1].startswith(b'=')
        assert row['exit']==int(name=='dirty_demo')
        record=dict(fixture=planned[name]['fixture'], argv=['python',*PYTEST], exit=result.returncode,
                    span=row['span'],raw_output=stdout)
        if name=='dirty_demo':
            assert b'=== Native pytest after the edit (exit 0) ===' in result.stdout
            record.update(native_exit=0, guard_exit=row['exit'])
        out[name]=record
    return dict(runs=out)

def main(command,*argv):
    if command=='observe':
        return observe(Path(argv[0]))
    if command=='declare':
        old, new, sha2=argv
        return dict(runs=plan(source(Path(old),OLD),source(Path(new),sha2)))
    assert command=='collect'
    decl, bundle, run, py1, src1, py2, src2=map(Path,argv)
    assert all(x.is_absolute() for x in (bundle,run,py1,src1,py2,src2))
    assert py1.parent.resolve()!=py2.parent.resolve() and src1.resolve()!=src2.resolve()
    raw=decl.read_bytes()
    cfg=json.loads(raw)
    assert cfg['reference']==OLD and cfg['candidate']!=OLD
    arms=[(src1,py1,'7.0.0'),(src2,py2,cfg['candidate_version'])]
    scripts=[source(item[0],cfg[key]) for key,item in zip(ROLES,arms,strict=True)]
    planned=plan(*scripts)
    assert all(cfg['runs'][k]==p for k,p in planned.items())
    run.mkdir(mode=0o700)
    results={}
    for role,(src,py,v),script in zip(ROLES,arms,scripts,strict=True):
        results[role]=collect(bundle,run,src,py,script,role,planned,v)
        assert source(src,cfg[role])==script
    assert decl.read_bytes()==raw
    return dict(declaration_sha256=sha(raw), arms=results)

if __name__=='__main__':
    if not __debug__: raise RuntimeError('assertions are required')
    print(json.dumps(main(*sys.argv[1:]),sort_keys=True))

